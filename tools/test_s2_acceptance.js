#!/usr/bin/env node
'use strict';

/*
 * ScopeSense Sprint 2 independent acceptance gate (06 QA).
 *
 *   node tools/test_s2_acceptance.js --self-test
 *   node tools/test_s2_acceptance.js --integrated --port 8926
 *
 * This gate always creates a fresh isolated SQLite database under tmp/, runs
 * the real Django demo/migrations with local ngspice, and drives a real local
 * Chrome profile over loopback CDP. It never mocks preview HTTP, never serves
 * product stubs and never touches the user's browser profile. Non-loopback
 * requests are blocked by Chrome's host resolver, not intercepted.
 *
 * Missing S2 host hooks/modules fail explicitly with exit code 1. See
 * docs/s2-acceptance.md for the morning rerun commands and status matrix.
 */

const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const net = require('node:net');
const crypto = require('node:crypto');
const { spawn, spawnSync } = require('node:child_process');

let chromium = null;
let playwrightLoadError = null;
try {
  ({ chromium } = require('playwright'));
} catch (error) {
  playwrightLoadError = error;
}

const ROOT = path.resolve(__dirname, '..');
const TMP_ROOT = path.join(ROOT, 'tmp');
const SHOTS_ROOT = path.join(TMP_ROOT, 'shots');
const RUNS_ROOT = path.join(TMP_ROOT, 's2-acceptance');

const MODULE_KEYS = ['coach', 'challenge', 'compare', 'recap'];
const MODULES = {
  coach: { key: 'coach', globalName: 'ScopeCoach', label: 'Guide' },
  challenge: { key: 'challenge', globalName: 'ScopeChallenge', label: 'Predict' },
  compare: { key: 'compare', globalName: 'ScopeCompare', label: 'Compare' },
  recap: { key: 'recap', globalName: 'ScopeRecap', label: 'Recap' },
};
const S2_ASSETS = [
  '/static/rc_coach.css', '/static/rc_coach.js',
  '/static/rc_challenge.css', '/static/rc_challenge.js',
  '/static/rc_compare.css', '/static/rc_compare.js',
  '/static/rc_recap.css', '/static/rc_recap.js',
];
const S2_REQUIRED_HOOKS = [
  'tools',
  'tab-coach', 'tab-challenge', 'tab-compare', 'tab-recap',
  'panel-coach', 'panel-challenge', 'panel-compare', 'panel-recap',
  'coach', 'challenge', 'compare', 'recap',
];
const STATE_KEYS = ['active', 'revision', 'resetId', 'status', 'r', 'f', 'probe', 'snapshot', 'history', 'busy'];
const HISTORY_KEYS = ['id', 'r', 'f', 'reading', 'verdict', 'nominal', 'suggested', 'saved'];
const BRIDGE_METHODS = ['setCircuit', 'setProbe', 'open', 'close'];
const VERDICTS = ['inconclusive', 'possible_input', 'consistent', 'mismatch'];
const PREVIEW_KEYS = [
  'resistance_ohm', 'frequency_hz', 'capacitance_f', 'input_vpp', 'output_vpp', 'rms_v',
  'gain_db', 'phase_deg', 'cutoff_hz', 'input_band', 'output_band', 'suggested_hz',
  'reading_vpp', 'verdict', 'drive', 'wave',
];
const R_MIN = 220;
const R_MAX = 4700;
const F_MIN = 50;
const F_MAX = 5000;
const C_DEFAULT = 1e-7;
const VIN_DEFAULT = 2.0;

const INTEGRATED_CHECKS = [
  'setup.self_tests',
  'setup.django_migrate_demo',
  'setup.django_server',
  'setup.local_chrome',
  's2.assets_loaded',
  's2.student_signin_role',
  's2.baseline_workspace_and_preview',
  's2.home_has_no_modules_outside_workspace',
  's2.tools_closed_by_default',
  's2.modules_present_exact_interface',
  's2.tools_open_and_four_tabs',
  's2.keyboard_tabs_and_focus',
  's2.module_mount_lifecycle',
  's2.module_interactions_all_four',
  's2.bridge_contract_and_state_broadcast',
  's2.real_sample_changes_and_history',
  's2.explicit_save_updates_history',
  's2.responsive_overflow',
  's2.mobile_tools_repeat',
  's2.destroy_on_exit_and_logout',
  's2.instructor_role_no_tools',
  's2.exam_disallowed_no_tools_or_leak',
  's2.network_and_design_audit',
];

/* -------------------------------------------------------------------------- */
/* Pure helpers and negative controls (shared by --self-test and integrated)  */
/* -------------------------------------------------------------------------- */

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function isClose(actual, expected, rel = 1e-3, absTol = 1e-4) {
  return isFiniteNumber(actual) && isFiniteNumber(expected) && Math.abs(actual - expected) <= Math.max(absTol, rel * Math.abs(expected));
}

function redactString(input, secrets = []) {
  let text = String(input == null ? '' : input);
  for (const secret of secrets || []) {
    if (!secret || String(secret).length < 4) continue;
    text = text.split(String(secret)).join('[secret]');
  }
  text = text.replace(/eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}/g, '[jwt]');
  text = text.replace(/(Bearer\s+)[A-Za-z0-9._~+\/-]+=*/gi, '$1[token]');
  text = text.replace(/("(?:token|password|secret|authorization)"\s*:\s*")[^"]*(")/gi, '$1[secret]$2');
  return text;
}

function redactDeep(value, secrets = []) {
  if (typeof value === 'string') return redactString(value, secrets);
  if (Array.isArray(value)) return value.map((item) => redactDeep(item, secrets));
  if (value && typeof value === 'object') {
    const out = {};
    for (const [key, item] of Object.entries(value)) {
      if (/^(password|token|secret|authorization|cookie)$/i.test(key)) out[key] = '[secret]';
      else out[key] = redactDeep(item, secrets);
    }
    return out;
  }
  return value;
}

function contractConstants() {
  return {
    modules: MODULES,
    moduleKeys: MODULE_KEYS,
    assets: S2_ASSETS,
    hooks: S2_REQUIRED_HOOKS,
    stateKeys: STATE_KEYS,
    historyKeys: HISTORY_KEYS,
    bridgeMethods: BRIDGE_METHODS,
  };
}

function missingContractReport({ assets = {}, moduleExports = {}, hooks = {} } = {}) {
  const missingAssets = S2_ASSETS.filter((asset) => assets[asset] !== 200);
  const missingGlobals = [];
  const badExports = [];
  for (const key of MODULE_KEYS) {
    const info = moduleExports[key] || null;
    if (!info || !info.present) {
      missingGlobals.push(MODULES[key].globalName);
      continue;
    }
    const keys = Array.isArray(info.keys) ? info.keys.slice().sort() : [];
    if (keys.length !== 1 || keys[0] !== 'mount' || info.mountType !== 'function') {
      badExports.push({ key, globalName: MODULES[key].globalName, keys, mountType: info.mountType });
    }
  }
  const missingHooks = S2_REQUIRED_HOOKS.filter((hook) => !hooks[hook]);
  return {
    ok: missingAssets.length === 0 && missingGlobals.length === 0 && badExports.length === 0 && missingHooks.length === 0,
    missingAssets,
    missingGlobals,
    badExports,
    missingHooks,
  };
}

function stateSummaryProblems(state) {
  const problems = [];
  if (!state || typeof state !== 'object' || Array.isArray(state)) return ['state is not an object'];
  const keys = Array.isArray(state.keys) ? state.keys.slice().sort() : [];
  const expectedKeys = STATE_KEYS.slice().sort();
  if (keys.join(',') !== expectedKeys.join(',')) problems.push(`state keys ${JSON.stringify(keys)} != ${JSON.stringify(expectedKeys)}`);
  if (!(state.active === null || MODULE_KEYS.includes(state.active))) problems.push(`invalid active ${JSON.stringify(state.active)}`);
  if (!Number.isInteger(state.revision) || state.revision < 0) problems.push(`invalid revision ${JSON.stringify(state.revision)}`);
  if (!Number.isInteger(state.resetId) || state.resetId < 0) problems.push(`invalid resetId ${JSON.stringify(state.resetId)}`);
  if (!['loading', 'ready', 'invalid', 'error'].includes(state.status)) problems.push(`invalid status ${JSON.stringify(state.status)}`);
  if (!isFiniteNumber(state.r) || !isFiniteNumber(state.f)) problems.push(`r/f not finite numbers (${state.r}/${state.f})`);
  else if (state.status === 'ready' && (state.r < R_MIN || state.r > R_MAX || state.f < F_MIN || state.f > F_MAX)) problems.push(`r/f out of range in ready state (${state.r}/${state.f})`);
  if (!['in', 'out'].includes(state.probe)) problems.push(`invalid probe ${JSON.stringify(state.probe)}`);
  if (typeof state.busy !== 'boolean') problems.push('busy is not boolean');
  if (state.snapshot !== null && state.snapshot !== undefined) {
    if (typeof state.snapshot !== 'object') problems.push('snapshot is not null/object');
    else {
      if (!isFiniteNumber(state.snapshot.r) || !isFiniteNumber(state.snapshot.f)) problems.push('snapshot summary lacks r/f');
      else if (!isClose(state.snapshot.r, state.r, 0, 1e-6) || !isClose(state.snapshot.f, state.f, 0, 1e-6)) {
        problems.push(`stale snapshot (${state.snapshot.r}/${state.snapshot.f}) for state (${state.r}/${state.f})`);
      }
    }
  }
  if (!Array.isArray(state.history)) problems.push('history is not an array');
  else {
    if (state.history.length > 50) problems.push(`history exceeds 50 entries (${state.history.length})`);
    const historyProblems = validateHistoryList(state.history);
    for (const issue of historyProblems) problems.push(`history: ${issue}`);
  }
  return problems;
}

function validateHistoryEntry(entry) {
  const problems = [];
  if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return ['entry is not an object'];
  const keys = Object.keys(entry).slice().sort();
  if (keys.join(',') !== HISTORY_KEYS.slice().sort().join(',')) problems.push(`keys ${JSON.stringify(keys)} != ${JSON.stringify(HISTORY_KEYS)}`);
  if (!Number.isInteger(entry.id) || entry.id <= 0) problems.push('id must be a positive integer');
  if (!isFiniteNumber(entry.r) || entry.r < R_MIN || entry.r > R_MAX) problems.push('r outside 220..4700');
  if (!isFiniteNumber(entry.f) || entry.f < F_MIN || entry.f > F_MAX) problems.push('f outside 50..5000');
  if (!isFiniteNumber(entry.reading) || entry.reading < 0 || entry.reading > 100) problems.push('reading outside 0..100');
  if (!VERDICTS.includes(entry.verdict)) problems.push(`unsupported verdict ${JSON.stringify(entry.verdict)}`);
  if (typeof entry.nominal !== 'boolean') problems.push('nominal must be boolean');
  if (!(entry.suggested === null || (Number.isFinite(entry.suggested) && entry.suggested >= F_MIN && entry.suggested <= F_MAX))) problems.push('suggested must be null or finite Hz');
  if (typeof entry.saved !== 'boolean') problems.push('saved must be boolean');
  return problems;
}

function validateHistoryList(history) {
  const problems = [];
  if (!Array.isArray(history)) return ['history is not an array'];
  if (history.length > 50) problems.push(`history has ${history.length} entries (max 50)`);
  const ids = new Set();
  for (let i = 0; i < history.length; i += 1) {
    const entryProblems = validateHistoryEntry(history[i]);
    for (const issue of entryProblems) problems.push(`entry[${i}]: ${issue}`);
    if (history[i] && Number.isInteger(history[i].id)) {
      if (ids.has(history[i].id)) problems.push(`duplicate check id ${history[i].id} (checks appear once; save updates same id)`);
      ids.add(history[i].id);
    }
    if (i > 0 && history[i] && history[i - 1] && typeof history[i - 1].id === 'number' && typeof history[i].id === 'number' && history[i].id > history[i - 1].id) {
      problems.push(`history is not newest-first at index ${i}`);
    }
  }
  return problems;
}

function validateBridgeCallRecord(call, moduleKey = '') {
  const problems = [];
  if (!call || typeof call !== 'object') return ['bridge call record missing'];
  if (!BRIDGE_METHODS.includes(call.method)) problems.push(`unknown bridge method ${JSON.stringify(call.method)}`);
  if (call.duringUpdate) problems.push(`${moduleKey || 'module'} called bridge.${call.method} from update()`);
  if (call.isPromise) problems.push(`bridge.${call.method} returned a thenable instead of a synchronous boolean`);
  if (call.resultType !== 'boolean') problems.push(`bridge.${call.method} returned ${call.resultType}, expected boolean`);
  if (call.error) problems.push(`bridge.${call.method} threw: ${call.error}`);
  if (call.method === 'setCircuit') {
    const args = call.args || {};
    if (args.kind !== 'object' || !isFiniteNumber(args.r) || !isFiniteNumber(args.f)) problems.push('setCircuit args must contain finite r/f');
    else if (args.r < R_MIN || args.r > R_MAX || args.f < F_MIN || args.f > F_MAX) problems.push(`setCircuit args out of range (${args.r}/${args.f})`);
  } else if (call.method === 'setProbe') {
    if (!['in', 'out'].includes(call.args)) problems.push(`setProbe args invalid (${JSON.stringify(call.args)})`);
  } else if (call.method === 'open') {
    if (!MODULE_KEYS.includes(call.args)) problems.push(`open args invalid (${JSON.stringify(call.args)})`);
  } else if (call.method === 'close') {
    if (call.args !== null && call.args !== undefined && call.args !== 'none') problems.push('close must be called without arguments');
  }
  return problems;
}

function validatePreviewResponse(body, resistance, frequency, reading = null) {
  const issues = [];
  if (!body || typeof body !== 'object' || Array.isArray(body)) return ['response is not a JSON object'];
  const keys = Object.keys(body).sort();
  if (keys.join(',') !== PREVIEW_KEYS.slice().sort().join(',')) issues.push(`response keys mismatch: ${keys.join(',')}`);
  for (const key of ['resistance_ohm', 'frequency_hz', 'capacitance_f', 'input_vpp', 'output_vpp', 'rms_v', 'gain_db', 'phase_deg', 'cutoff_hz']) {
    if (!isFiniteNumber(body[key])) issues.push(`${key} is not finite`);
  }
  if (isFiniteNumber(body.resistance_ohm) && !isClose(body.resistance_ohm, resistance, 0, 1e-6)) issues.push('resistance echo mismatch');
  if (isFiniteNumber(body.frequency_hz) && !isClose(body.frequency_hz, frequency, 0, 1e-6)) issues.push('frequency echo mismatch');
  if (isFiniteNumber(body.capacitance_f) && !isClose(body.capacitance_f, C_DEFAULT, 1e-6, 1e-12)) issues.push('capacitance mismatch');
  if (isFiniteNumber(body.input_vpp) && !isClose(body.input_vpp, VIN_DEFAULT, 1e-6, 1e-9)) issues.push('input_vpp mismatch');
  const cutoff = 1 / (2 * Math.PI * resistance * C_DEFAULT);
  const output = VIN_DEFAULT / Math.hypot(1, frequency / cutoff);
  if (isFiniteNumber(body.output_vpp) && !isClose(body.output_vpp, output, 1e-3, 1e-4)) issues.push(`output_vpp ${body.output_vpp} != analytic ${output}`);
  if (isFiniteNumber(body.cutoff_hz) && !isClose(body.cutoff_hz, cutoff, 1e-3, 1e-4)) issues.push('cutoff_hz mismatch');
  if (body.verdict !== 'preview') issues.push(`expected preview verdict, got ${body.verdict}`);
  if (body.reading_vpp !== null) issues.push('preview reading_vpp must be null');
  for (const channel of ['drive', 'wave']) {
    const arr = body[channel];
    if (!Array.isArray(arr) || arr.length < 128) { issues.push(`${channel} needs >=128 pairs`); continue; }
    let lastT = -Infinity;
    for (let i = 0; i < arr.length; i += 1) {
      const pair = arr[i];
      if (!Array.isArray(pair) || pair.length !== 2 || !isFiniteNumber(pair[0]) || !isFiniteNumber(pair[1])) { issues.push(`${channel}[${i}] malformed`); break; }
      if (pair[0] < lastT - 1e-15) { issues.push(`${channel} times unsorted`); break; }
      lastT = pair[0];
    }
  }
  if (Array.isArray(body.drive) && Array.isArray(body.wave) && body.drive.length !== body.wave.length) issues.push('drive/wave lengths differ');
  if (issues.length === 0) {
    const drivePp = Math.max(...body.drive.map((p) => p[1])) - Math.min(...body.drive.map((p) => p[1]));
    const wavePp = Math.max(...body.wave.map((p) => p[1])) - Math.min(...body.wave.map((p) => p[1]));
    if (!isClose(drivePp, VIN_DEFAULT, 0.03, 0.05)) issues.push(`drive pp ${drivePp} != 2 Vpp`);
    if (!isClose(wavePp, body.output_vpp, 0.03, 0.05)) issues.push(`wave pp ${wavePp} != output_vpp ${body.output_vpp}`);
  }
  return issues;
}

function auditNetwork(events) {
  const problems = [];
  for (const item of events.externalRequests || []) problems.push(`external request: ${item.url || JSON.stringify(item)}`);
  for (const item of events.requestFailures || []) {
    if (!/ERR_ABORTED/i.test(item.error || '')) problems.push(`failed request: ${item.method} ${item.url} ${item.error}`);
  }
  for (const item of events.badResponses || []) problems.push(`HTTP ${item.status} ${item.method} ${item.path}`);
  for (const item of events.pageErrors || []) problems.push(`page error: ${item.message || item}`);
  for (const item of events.consoleErrors || []) problems.push(`console error: ${item.text || item}`);
  for (const item of events.downloads || []) problems.push(`browser download: ${item.suggestedFilename || item.url || JSON.stringify(item)}`);
  for (const item of events.popups || []) problems.push(`unexpected popup: ${item}`);
  return problems;
}

function speechProblems(speechLog, allowedKey = null) {
  const problems = [];
  for (const item of speechLog || []) {
    if (item.kind !== 'speak') continue;
    if (!allowedKey) {
      problems.push(`auto-speech before user action: ${item.text || '(utterance)'}`);
      continue;
    }
    if (item.active !== allowedKey || item.interaction !== allowedKey) {
      problems.push(`speech outside active user-initiated ${allowedKey}: active=${item.active} interaction=${item.interaction}`);
    }
  }
  return problems;
}

function toolStateProblems(info) {
  const problems = [];
  if (!info || !info.exists) return ['Practice tools disclosure [data-s2="tools"] is missing'];
  if (info.expanded) problems.push('Practice tools are expanded on the initial workspace view');
  if (info.tabsVisible > 0) problems.push('tool tabs are visible before opening the disclosure');
  if (Array.isArray(info.panelsVisible) && info.panelsVisible.length > 0) problems.push(`panels visible before opening: ${info.panelsVisible.join(',')}`);
  return problems;
}

function emojiProblems(text) {
  const cleaned = String(text || '').replace(/[\u2190-\u21ff\u2300-\u23ff\u25a0-\u25ff\u2022\u2013\u2014\u00b7\u2026\u00b5\u03a9\u00d7\u00b1\u2264\u2265]/g, '');
  const found = cleaned.match(/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}]/gu) || [];
  return found.length ? [`emoji found: ${[...new Set(found)].join(' ')}`] : [];
}

function gradientProblems(styles) {
  return (styles || []).filter((value) => /gradient\s*\(/i.test(String(value || ''))).map((value) => `gradient background: ${value}`);
}

function validateS2TextContracts(text) {
  const problems = [];
  if (/\b(Cascade|GPT|OpenAI|Gemini|LLM)\b/i.test(String(text || ''))) problems.push('mentions external/cloud AI branding');
  return problems;
}

function runSelfTest() {
  const results = [];
  const add = (name, fn) => {
    try {
      fn();
      results.push({ name, status: 'pass' });
    } catch (error) {
      results.push({ name, status: 'fail', error: String(error && error.message ? error.message : error) });
    }
  };
  const assert = (cond, msg) => { if (!cond) throw new Error(msg); };
  const eq = (a, b, msg) => { if (a !== b) throw new Error(msg || `${JSON.stringify(a)} != ${JSON.stringify(b)}`); };

  add('contract constants include exact S2 hooks and labels', () => {
    const c = contractConstants();
    assert(c.moduleKeys.join(',') === 'coach,challenge,compare,recap', 'module keys/order wrong');
    eq(c.modules.coach.label, 'Guide');
    eq(c.modules.challenge.label, 'Predict');
    eq(c.modules.compare.label, 'Compare');
    eq(c.modules.recap.label, 'Recap');
    for (const key of c.moduleKeys) {
      assert(c.hooks.includes(`tab-${key}`) && c.hooks.includes(`panel-${key}`) && c.hooks.includes(key), `missing hooks for ${key}`);
      eq(c.modules[key].globalName, `Scope${key[0].toUpperCase()}${key.slice(1)}`);
    }
    eq(c.assets.length, 8, 'expected eight module assets');
  });

  add('negative control: missing assets/modules/hooks are reported explicitly', () => {
    const empty = missingContractReport({ assets: {}, moduleExports: {}, hooks: {} });
    assert(empty.ok === false, 'empty contract unexpectedly ok');
    eq(empty.missingAssets.length, 8, 'missing assets count');
    eq(empty.missingGlobals.length, 4, 'missing module globals count');
    eq(empty.missingHooks.length, S2_REQUIRED_HOOKS.length, 'missing hooks count');
    const assetsOk = Object.fromEntries(S2_ASSETS.map((a) => [a, 200]));
    const exportsOk = Object.fromEntries(MODULE_KEYS.map((key) => [key, { present: true, keys: ['mount'], mountType: 'function' }]));
    const hooksOk = Object.fromEntries(S2_REQUIRED_HOOKS.map((h) => [h, true]));
    assert(missingContractReport({ assets: assetsOk, moduleExports: exportsOk, hooks: hooksOk }).ok === true, 'complete synthetic contract should pass');
    const badExport = missingContractReport({
      assets: assetsOk,
      moduleExports: { ...exportsOk, recap: { present: true, keys: ['mount', 'extra'], mountType: 'function' } },
      hooks: hooksOk,
    });
    assert(badExport.ok === false && badExport.badExports.length === 1, 'extra module export should fail');
  });

  add('negative control: auto-open tools state is rejected', () => {
    assert(toolStateProblems({ exists: false }).length === 1, 'missing tools hook not detected');
    assert(toolStateProblems({ exists: true, expanded: true, tabsVisible: 0, panelsVisible: [] }).length === 1, 'expanded initial tools not detected');
    assert(toolStateProblems({ exists: true, expanded: false, tabsVisible: 0, panelsVisible: ['panel-coach'] }).length === 1, 'visible initial panel not detected');
    eq(toolStateProblems({ exists: true, expanded: false, tabsVisible: 0, panelsVisible: [] }).length, 0);
  });

  const validState = {
    keys: STATE_KEYS.slice(), active: 'coach', revision: 2, resetId: 0, status: 'ready', r: 1000, f: 1000,
    probe: 'out', snapshot: { r: 1000, f: 1000 }, history: [], busy: false,
  };
  const validEntry = { id: 1, r: 1000, f: 1000, reading: 1.69, verdict: 'consistent', nominal: true, suggested: null, saved: false };

  add('state contract accepts valid state and rejects stale/malformed states', () => {
    eq(stateSummaryProblems(validState).length, 0);
    eq(stateSummaryProblems({ ...validState, snapshot: { r: 4700, f: 1000 } }).length > 0, true, 'stale snapshot not rejected');
    eq(stateSummaryProblems({ ...validState, keys: STATE_KEYS.filter((k) => k !== 'busy') }).length > 0, true, 'missing state key not rejected');
    eq(stateSummaryProblems({ ...validState, status: 'done' }).length > 0, true, 'invalid status not rejected');
    eq(stateSummaryProblems({ ...validState, probe: 'both' }).length > 0, true, 'invalid probe not rejected');
    eq(stateSummaryProblems({ ...validState, revision: -1 }).length > 0, true, 'negative revision not rejected');
    eq(stateSummaryProblems({ ...validState, history: [validEntry, validEntry] }).length > 0, true, 'duplicate history id not rejected');
  });

  add('history contract validates shape, order, max 50 and saved update without duplicate', () => {
    eq(validateHistoryEntry(validEntry).length, 0);
    eq(validateHistoryList([validEntry]).length, 0);
    eq(validateHistoryEntry({ ...validEntry, extra: true }).length > 0, true, 'extra history key not rejected');
    eq(validateHistoryEntry({ ...validEntry, saved: 'yes' }).length > 0, true, 'non-boolean saved not rejected');
    eq(validateHistoryEntry({ ...validEntry, verdict: 'preview' }).length > 0, true, 'preview verdict in checked history not rejected');
    const savedEntry = { ...validEntry, saved: true };
    eq(validateHistoryList([savedEntry]).length, 0, 'saved update same id should remain valid');
    eq(validateHistoryList([validEntry, savedEntry]).length > 0, true, 'duplicate id should fail');
    eq(validateHistoryList([{ ...validEntry, id: 1 }, { ...validEntry, id: 2 }]).length > 0, true, 'not newest-first should fail');
    const over = Array.from({ length: 51 }, (_, i) => ({ ...validEntry, id: 51 - i }));
    eq(validateHistoryList(over).length > 0, true, 'more than 50 entries should fail');
  });

  add('negative control: bridge calls must be synchronous boolean and valid', () => {
    eq(validateBridgeCallRecord({ method: 'setProbe', args: 'in', resultType: 'boolean', resultValue: true, isPromise: false, duringUpdate: false }).length, 0);
    eq(validateBridgeCallRecord({ method: 'setProbe', args: 'in', resultType: 'object', isPromise: true, duringUpdate: false }).length > 0, true, 'promise result not rejected');
    eq(validateBridgeCallRecord({ method: 'setCircuit', args: { kind: 'object', r: 100, f: 1000 }, resultType: 'boolean', isPromise: false, duringUpdate: false }).length > 0, true, 'R out of range not rejected');
    eq(validateBridgeCallRecord({ method: 'open', args: 'Coach', resultType: 'boolean', isPromise: false, duringUpdate: false }).length > 0, true, 'uppercase open key not rejected');
    eq(validateBridgeCallRecord({ method: 'setProbe', args: 'in', resultType: 'boolean', isPromise: false, duringUpdate: true }).length > 0, true, 'bridge call from update not rejected');
  });

  add('negative control: preview snapshot validator catches wrong/stale payloads', () => {
    const cutoff = 1 / (2 * Math.PI * 1000 * C_DEFAULT);
    const out = VIN_DEFAULT / Math.hypot(1, 1000 / cutoff);
    const samples = Array.from({ length: 128 }, (_, i) => [i * 1e-5, 0]);
    const drive = samples.map(([t]) => [t, Math.sin(2 * Math.PI * 1000 * t)]);
    const wave = samples.map(([t]) => [t, (out / 2) * Math.sin(2 * Math.PI * 1000 * t - 0.5)]);
    const good = {
      resistance_ohm: 1000, frequency_hz: 1000, capacitance_f: C_DEFAULT, input_vpp: 2, output_vpp: out,
      rms_v: out / (2 * Math.SQRT2), gain_db: 20 * Math.log10(out / 2), phase_deg: -Math.atan(1) * 180 / Math.PI,
      cutoff_hz: cutoff, input_band: [1.9, 2.1], output_band: [out * 0.95, out * 1.05], suggested_hz: null,
      reading_vpp: null, verdict: 'preview', drive, wave,
    };
    eq(validatePreviewResponse(good, 1000, 1000).length, 0);
    eq(validatePreviewResponse({ ...good, output_vpp: out + 0.2 }, 1000, 1000).length > 0, true, 'wrong output_vpp not rejected');
    eq(validatePreviewResponse({ ...good, wave: wave.slice(0, 64) }, 1000, 1000).length > 0, true, 'short wave not rejected');
    eq(validatePreviewResponse({ ...good, verdict: 'consistent' }, 1000, 1000).length > 0, true, 'non-preview verdict not rejected');
    eq(validatePreviewResponse({ ...good, extra: 1 }, 1000, 1000).length > 0, true, 'extra payload key not rejected');
  });

  add('negative control: network audit catches external requests, errors, downloads and 5xx', () => {
    eq(auditNetwork({}).length, 0);
    eq(auditNetwork({ externalRequests: [{ url: 'https://example.com/x.js' }] }).length, 1);
    eq(auditNetwork({ requestFailures: [{ url: 'http://127.0.0.1/x', error: 'net::ERR_FAILED' }] }).length, 1);
    eq(auditNetwork({ requestFailures: [{ url: 'http://127.0.0.1/x', error: 'net::ERR_ABORTED' }] }).length, 0);
    eq(auditNetwork({ badResponses: [{ status: 500, method: 'GET', path: '/x' }] }).length, 1);
    eq(auditNetwork({ pageErrors: ['boom'] }).length, 1);
    eq(auditNetwork({ consoleErrors: ['noise'] }).length, 1);
    eq(auditNetwork({ downloads: [{ suggestedFilename: 'x.pdf' }] }).length, 1);
    eq(auditNetwork({ popups: ['about:blank'] }).length, 1);
  });

  add('negative control: auto-speech and off-tab speech are rejected', () => {
    eq(speechProblems([], null).length, 0);
    assert(speechProblems([{ kind: 'speak', text: 'hi', active: 'coach', interaction: null }], null).length === 1, 'auto speech not detected');
    eq(speechProblems([{ kind: 'speak', text: 'hi', active: 'coach', interaction: 'coach' }], 'coach').length, 0);
    assert(speechProblems([{ kind: 'speak', text: 'hi', active: 'challenge', interaction: 'coach' }], 'coach').length === 1, 'off-tab speech not detected');
  });

  add('negative control: emoji, gradients and cloud-AI copy are flagged', () => {
    eq(emojiProblems('Calm editorial guide · 1 kΩ — 100 nF').length, 0);
    assert(emojiProblems('Guide 🚀').length === 1, 'emoji not flagged');
    eq(gradientProblems(['none', '#191b1e']).length, 0);
    assert(gradientProblems(['linear-gradient(red, blue)']).length === 1, 'gradient not flagged');
    eq(validateS2TextContracts('Local offline practice with real ngspice.').length, 0);
    assert(validateS2TextContracts('Ask Gemini for the answer').length > 0, 'cloud AI copy not flagged');
  });

  add('secret redaction removes tokens/passwords before reporting', () => {
    const secret = 'demo-secret-password';
    const text = redactString(`password=${secret} Bearer abc.def.ghi eyJabcdefgh.abcdefghijk.abcdef`, [secret]);
    assert(!text.includes(secret), 'known secret leaked');
    assert(!text.includes('abc.def.ghi'), 'bearer leaked');
    assert(!/eyJabcdefgh/.test(text), 'jwt leaked');
    const obj = redactDeep({ password: 'x', nested: { token: 'y', keep: secret } }, [secret]);
    eq(obj.password, '[secret]');
    eq(obj.nested.token, '[secret]');
    eq(obj.nested.keep, '[secret]');
  });

  const passed = results.filter((r) => r.status === 'pass').length;
  const failed = results.length - passed;
  return { passed, failed, total: results.length, results };
}

/* -------------------------------------------------------------------------- */
/* Browser spy: records S2 module mounts/updates/destroy and speech calls      */
/* -------------------------------------------------------------------------- */

function installS2Spy() {
  if (window.__s2Spy) return;
  const defs = {
    coach: { prop: 'ScopeCoach' },
    challenge: { prop: 'ScopeChallenge' },
    compare: { prop: 'ScopeCompare' },
    recap: { prop: 'ScopeRecap' },
  };
  const activeKeyFromDom = () => {
    for (const key of Object.keys(defs)) {
      const tab = document.querySelector(`[data-s2="tab-${key}"]`);
      if (tab && (tab.getAttribute('aria-selected') === 'true' || tab.getAttribute('data-active') === 'true' || (tab.className && typeof tab.className === 'string' && /\b(is-active|active)\b/.test(tab.className)))) return key;
    }
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]') && el.getAttribute('aria-hidden') !== 'true';
    };
    const panels = [...document.querySelectorAll('[data-s2^="panel-"]')].filter(visible).map((el) => el.getAttribute('data-s2').replace(/^panel-/, ''));
    return panels.length === 1 ? panels[0] : null;
  };
  const summarizeSnapshot = (snap) => {
    if (!snap || typeof snap !== 'object') return null;
    return {
      keys: Object.keys(snap),
      r: snap.resistance_ohm,
      f: snap.frequency_hz,
      output_vpp: snap.output_vpp,
      verdict: snap.verdict,
      suggested_hz: snap.suggested_hz,
      reading_vpp: snap.reading_vpp,
      driveLen: Array.isArray(snap.drive) ? snap.drive.length : null,
      waveLen: Array.isArray(snap.wave) ? snap.wave.length : null,
      driveHead: Array.isArray(snap.drive) && Array.isArray(snap.drive[0]) ? snap.drive[0].slice(0, 2) : null,
      waveHead: Array.isArray(snap.wave) && Array.isArray(snap.wave[0]) ? snap.wave[0].slice(0, 2) : null,
    };
  };
  const summarizeState = (state) => {
    if (!state || typeof state !== 'object') return { keys: [], invalid: 'state is not an object' };
    const history = Array.isArray(state.history) ? state.history.slice(0, 60).map((entry) => {
      if (!entry || typeof entry !== 'object') return { invalid: true };
      const out = {};
      for (const k of Object.keys(entry)) out[k] = entry[k];
      return out;
    }) : state.history;
    return {
      keys: Object.keys(state),
      active: state.active,
      revision: state.revision,
      resetId: state.resetId,
      status: state.status,
      r: state.r,
      f: state.f,
      probe: state.probe,
      busy: state.busy,
      snapshot: summarizeSnapshot(state.snapshot),
      history,
      frozen: Object.isFrozen(state),
      plainProto: Object.getPrototypeOf(state) === Object.prototype,
    };
  };
  const spy = {
    modules: {},
    speech: [],
    inUpdate: false,
    lastInteractionModule: null,
    rootSeq: 0,
    opens: 0,
  };
  window.__s2Spy = spy;

  for (const key of Object.keys(defs)) {
    const prop = defs[key].prop;
    const api = { exports: null, exportsRawKeys: null, assignments: 0, defineError: null, records: [], lastRootElement: null, lastRootToken: null };
    spy.modules[key] = api;
    let stored;
    try {
      Object.defineProperty(window, prop, {
        configurable: true,
        enumerable: true,
        get() { return stored; },
        set(value) {
          api.assignments += 1;
          if (value && typeof value === 'object' && typeof value.mount === 'function' && !value.__s2Wrapped) {
            const rawKeys = Object.keys(value);
            api.exportsRawKeys = rawKeys.slice();
            api.exports = { present: true, keys: rawKeys.slice(), mountType: typeof value.mount };
            const original = value;
            const wrapped = {
              mount(root, bridge) {
                const token = (spy.rootSeq += 1);
                if (root && root.nodeType === 1) {
                  try { root.__s2MountToken = token; } catch (_) { /* ignore */ }
                }
                const rec = {
                  key,
                  token,
                  at: Math.round(performance.now()),
                  rootConnectedAtMount: Boolean(root && root.isConnected),
                  rootTag: root && root.tagName ? root.tagName.toLowerCase() : '',
                  bridgeKeys: bridge && typeof bridge === 'object' ? Object.keys(bridge).sort() : [],
                  bridgeMethods: bridge ? ['setCircuit', 'setProbe', 'open', 'close'].filter((m) => typeof bridge[m] === 'function') : [],
                  mountReturnKeys: null,
                  returnedUpdate: false,
                  returnedDestroy: false,
                  mountError: null,
                  updates: [],
                  updateCount: 0,
                  destroyCalls: 0,
                  updateAfterDestroy: 0,
                  bridgeCalls: [],
                };
                api.lastRootElement = root || null;
                api.lastRootToken = token;
                api.records.push(rec);
                const proxy = {};
                for (const method of ['setCircuit', 'setProbe', 'open', 'close']) {
                  proxy[method] = function bridgeProxy(...args) {
                    let result;
                    let error = null;
                    try {
                      result = bridge[method](...args);
                    } catch (err) {
                      error = String(err && err.message ? err.message : err);
                      rec.bridgeCalls.push({ method, args: args, argsSummary: null, resultType: 'throw', resultValue: null, isPromise: false, duringUpdate: Boolean(spy.inUpdate), error, activeAtCall: activeKeyFromDom() });
                      throw err;
                    }
                    const first = args.length ? args[0] : undefined;
                    let argsSummary = null;
                    if (method === 'setCircuit') {
                      argsSummary = {
                        kind: first && typeof first === 'object' ? 'object' : typeof first,
                        keys: first && typeof first === 'object' ? Object.keys(first) : null,
                        r: first && typeof first === 'object' ? first.r : undefined,
                        f: first && typeof first === 'object' ? first.f : undefined,
                      };
                    } else if (method === 'close') {
                      argsSummary = args.length ? 'unexpected-args' : 'none';
                    } else {
                      argsSummary = first;
                    }
                    rec.bridgeCalls.push({
                      method,
                      args: argsSummary,
                      resultType: typeof result,
                      resultValue: typeof result === 'boolean' ? result : (result === null || result === undefined || typeof result === 'number' || typeof result === 'string' ? result : '[object]'),
                      isPromise: Boolean(result && typeof result.then === 'function'),
                      duringUpdate: Boolean(spy.inUpdate),
                      error: null,
                      activeAtCall: activeKeyFromDom(),
                    });
                    if (rec.bridgeCalls.length > 200) rec.bridgeCalls.splice(0, rec.bridgeCalls.length - 200);
                    return result;
                  };
                }
                let inner = null;
                try {
                  inner = original.mount.call(original, root, proxy);
                } catch (err) {
                  rec.mountError = String(err && err.stack ? err.stack : err);
                  throw err;
                }
                rec.mountReturnKeys = inner && typeof inner === 'object' ? Object.keys(inner).sort() : [];
                rec.returnedUpdate = Boolean(inner && typeof inner.update === 'function');
                rec.returnedDestroy = Boolean(inner && typeof inner.destroy === 'function');
                const wrappedApi = {
                  update(state) {
                    if (rec.destroyCalls > 0) rec.updateAfterDestroy += 1;
                    rec.updateCount += 1;
                    rec.updates.push(summarizeState(state));
                    if (rec.updates.length > 300) rec.updates.splice(0, rec.updates.length - 300);
                    spy.inUpdate = true;
                    try {
                      return inner.update(state);
                    } finally {
                      spy.inUpdate = false;
                    }
                  },
                  destroy() {
                    rec.destroyCalls += 1;
                    return inner.destroy();
                  },
                };
                return wrappedApi;
              },
            };
            Object.defineProperty(wrapped, '__s2Wrapped', { value: true, enumerable: false });
            stored = wrapped;
            return;
          }
          stored = value;
        },
      });
    } catch (error) {
      api.defineError = String(error && error.message ? error.message : error);
    }
  }

  try {
    const synth = window.speechSynthesis;
    if (synth) {
      const originalSpeak = typeof synth.speak === 'function' ? synth.speak.bind(synth) : null;
      if (originalSpeak) {
        synth.speak = function patchedSpeak(utterance) {
          spy.speech.push({
            kind: 'speak',
            text: utterance && utterance.text ? String(utterance.text).slice(0, 120) : '',
            active: activeKeyFromDom(),
            interaction: spy.lastInteractionModule || null,
            at: Math.round(performance.now()),
          });
          try { return originalSpeak(utterance); } catch (_) { return undefined; }
        };
      }
      const originalCancel = typeof synth.cancel === 'function' ? synth.cancel.bind(synth) : null;
      if (originalCancel) {
        synth.cancel = function patchedCancel() {
          spy.speech.push({ kind: 'cancel', active: activeKeyFromDom(), interaction: spy.lastInteractionModule || null, at: Math.round(performance.now()) });
          try { return originalCancel(); } catch (_) { return undefined; }
        };
      }
    }
  } catch (_) { /* speech spy is best effort */ }
  try {
    window.open = function blockedOpen() { spy.opens += 1; return null; };
  } catch (_) { /* ignore */ }
}

async function readSpy(page) {
  return page.evaluate(() => {
    const spy = window.__s2Spy;
    if (!spy) return null;
    const modules = {};
    for (const key of Object.keys(spy.modules)) {
      const mod = spy.modules[key];
      const lastRoot = mod.lastRootElement;
      modules[key] = {
        exports: mod.exports,
        exportsRawKeys: mod.exportsRawKeys,
        assignments: mod.assignments,
        defineError: mod.defineError,
        lastRootConnected: Boolean(lastRoot && lastRoot.isConnected),
        lastRootTag: lastRoot && lastRoot.tagName ? lastRoot.tagName.toLowerCase() : '',
        lastRootToken: mod.lastRootToken,
        lastDomToken: lastRoot ? lastRoot.__s2MountToken || null : null,
        records: mod.records.map((rec) => ({
          key: rec.key,
          token: rec.token,
          at: rec.at,
          rootConnectedAtMount: rec.rootConnectedAtMount,
          rootTag: rec.rootTag,
          bridgeKeys: rec.bridgeKeys,
          bridgeMethods: rec.bridgeMethods,
          mountReturnKeys: rec.mountReturnKeys,
          returnedUpdate: rec.returnedUpdate,
          returnedDestroy: rec.returnedDestroy,
          mountError: rec.mountError,
          updates: rec.updates,
          updateCount: rec.updateCount,
          destroyCalls: rec.destroyCalls,
          updateAfterDestroy: rec.updateAfterDestroy,
          bridgeCalls: rec.bridgeCalls,
        })),
      };
    }
    return { modules, speech: spy.speech.slice(), opens: spy.opens, inUpdate: spy.inUpdate, lastInteractionModule: spy.lastInteractionModule };
  });
}

/* -------------------------------------------------------------------------- */
/* Environment, setup and browser monitoring                                  */
/* -------------------------------------------------------------------------- */

function commandExists(command) {
  if (!command) return false;
  if (path.isAbsolute(command) || command.includes(path.sep) || command.includes('/')) return fs.existsSync(command);
  const result = spawnSync(process.platform === 'win32' ? 'where' : 'which', [command], { encoding: 'utf8', windowsHide: true, timeout: 5000 });
  return result.status === 0;
}

function resolveTools() {
  const home = os.homedir();
  const pythonCandidates = [
    process.env.S2_PYTHON,
    process.env.S1_PYTHON,
    process.env.SCOPE_PYTHON,
    process.env.PYTHON,
    process.platform === 'win32' ? path.join(home, 'AppData', 'Local', 'ScopeSense', 'venv', 'Scripts', 'python.exe') : '',
    process.platform === 'win32' ? 'python.exe' : 'python3',
    'python',
  ].filter(Boolean);
  const python = pythonCandidates.find((command) => fs.existsSync(command) || commandExists(command)) || '';
  const chromeCandidates = [
    process.env.CHROME_PATH,
    process.platform === 'win32' ? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' : '',
    process.platform === 'win32' ? 'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe' : '',
    process.platform === 'darwin' ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : '',
    process.platform !== 'win32' && process.platform !== 'darwin' ? '/usr/bin/google-chrome' : '',
  ].filter(Boolean);
  const chrome = chromeCandidates.find((candidate) => fs.existsSync(candidate)) || '';
  const ngspiceCandidates = [
    process.env.NGSPICE,
    process.platform === 'win32' ? path.join(home, 'AppData', 'Local', 'ScopeSense', 'ngspice_fftw.exe') : '',
  ].filter(Boolean);
  const ngspice = ngspiceCandidates.find((candidate) => fs.existsSync(candidate)) || '';
  return { python, chrome, ngspice };
}

function killPidTree(pid) {
  if (!pid) return;
  try {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true, timeout: 15000 });
    } else {
      try { process.kill(-pid, 'SIGKILL'); } catch (_) { process.kill(pid, 'SIGKILL'); }
    }
  } catch (_) { /* best effort, PID-scoped only */ }
}

function removeDirWithRetry(dir) {
  for (let i = 0; i < 6; i += 1) {
    try {
      if (dir && fs.existsSync(dir)) fs.rmSync(dir, { recursive: true, force: true });
      return;
    } catch (_) {
      // Windows may briefly hold Chrome profile files; retry shortly.
      try { spawnSync(process.platform === 'win32' ? 'cmd' : 'sleep', process.platform === 'win32' ? ['/c', 'timeout', '/t', '1', '/nobreak', '>nul'] : ['1'], { stdio: 'ignore', windowsHide: true, timeout: 2000 }); } catch (_) { /* ignore */ }
    }
  }
}

function sanitizeChildEnv(tools, ctx, port) {
  const env = { ...process.env };
  for (const key of ['GEMINI_API_KEY', 'GOOGLE_API_KEY', 'AZURE_SPEECH_KEY', 'TELEGRAM_BOT_TOKEN', 'SCOPESENSE_SINA_MODEL', 'DEMO_PASSWORD', 'POSTGRES_HOST', 'ELECTRON_RUN_AS_NODE']) delete env[key];
  env.SCOPE_HOME = ctx.scopeHome;
  env.DJANGO_SETTINGS_MODULE = 'scope.settings';
  env.SCOPE_LIVE_STATIC = '1';
  env.SCOPE_HOSTS = '127.0.0.1,localhost,testserver';
  env.DJANGO_SECRET_KEY = 'offline-s2-06-isolated-local-tests-only-2026-' + crypto.randomBytes(8).toString('hex');
  env.PYTHONUTF8 = '1';
  env.PYTHONDONTWRITEBYTECODE = '1';
  env.OMP_NUM_THREADS = '1';
  env.OPENBLAS_NUM_THREADS = '1';
  env.MKL_NUM_THREADS = '1';
  env.OPENCV_FOR_THREADS_NUM = '1';
  env.YOLO_OFFLINE = 'true';
  env.HF_HUB_OFFLINE = '1';
  env.TRANSFORMERS_OFFLINE = '1';
  env.PIP_NO_INDEX = '1';
  env.UV_OFFLINE = '1';
  env.YOLO_CONFIG_DIR = path.join(TMP_ROOT, 'yolo');
  env.PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1';
  env.NO_PROXY = 'http://127.0.0.1,http://localhost';
  env.S2_ACCEPTANCE_PORT = String(port);
  return env;
}

function runSync(command, args, options = {}) {
  const started = Date.now();
  const result = spawnSync(command, args, {
    cwd: ROOT,
    env: options.env || process.env,
    encoding: 'utf8',
    input: options.input,
    timeout: options.timeoutMs || 120000,
    windowsHide: true,
    maxBuffer: 8 * 1024 * 1024,
  });
  return {
    status: result.status,
    error: result.error ? String(result.error.message || result.error) : '',
    stdout: result.stdout || '',
    stderr: result.stderr || '',
    durationMs: Date.now() - started,
  };
}

function findFreePort(preferred) {
  return new Promise((resolve) => {
    const tryListen = (port, fallback) => {
      const server = net.createServer();
      server.once('error', () => {
        if (!fallback) resolve(null);
        else resolve(null);
      });
      server.once('listening', () => {
        const chosen = server.address().port;
        server.close(() => resolve({ port: chosen, preferredBusy: port !== preferred }));
      });
      server.listen(port, '127.0.0.1');
    };
    const probe = net.createServer();
    probe.once('error', () => tryListen(0, true));
    probe.once('listening', () => {
      probe.close(() => resolve({ port: preferred, preferredBusy: false }));
    });
    probe.listen(preferred, '127.0.0.1');
  });
}

function gateError(message, details) {
  const error = new Error(message);
  if (details !== undefined) error.details = details;
  return error;
}

function assert(condition, message, details) {
  if (!condition) throw gateError(message, details);
}

async function waitUntil(predicate, timeoutMs = 10000, label = 'condition', intervalMs = 50) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const value = await predicate();
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await sleep(intervalMs);
  }
  throw new Error(`Timed out waiting for ${label}${lastError ? ` (${lastError.message})` : ''}`);
}

function createContext(options) {
  const now = new Date();
  const stamp = now.toISOString().replace(/[-:.]/g, '').slice(0, 15);
  const runId = `integrated-${stamp}-${process.pid}-${crypto.randomBytes(3).toString('hex')}`;
  const runDir = path.join(RUNS_ROOT, runId);
  const shotsDir = path.join(SHOTS_ROOT, runId);
  const scopeHome = path.join(runDir, 'scope-home');
  const profileDir = path.join(runDir, 'chrome-profile');
  for (const dir of [runDir, shotsDir, scopeHome, profileDir]) fs.mkdirSync(dir, { recursive: true });
  return {
    mode: 'integrated',
    options,
    runId,
    startedAt: now.toISOString(),
    startMs: Date.now(),
    runDir,
    shotsDir,
    scopeHome,
    profileDir,
    summaryPath: path.join(runDir, 'summary.json'),
    latestPath: path.join(RUNS_ROOT, 'latest-integrated.json'),
    serverLogPath: path.join(runDir, 'server.log'),
    artifacts: [],
    secrets: [],
    network: [],
    previewLog: [],
    measureLog: [],
    pageErrors: [],
    consoleErrors: [],
    requestFailures: [],
    externalRequests: [],
    downloads: [],
    popups: [],
    dialogs: [],
    server: null,
    browser: null,
    browserProcess: null,
    context: null,
    pages: [],
    cleanupDone: false,
    evidence: {},
    savedCount: 0,
  };
}

function recordShot(ctx, page, name, options = {}) {
  const safeName = name.replace(/[^a-zA-Z0-9._-]/g, '_');
  const target = path.join(ctx.shotsDir, safeName.endsWith('.png') ? safeName : `${safeName}.png`);
  return page.screenshot({ path: target, fullPage: !!options.fullPage }).then(() => {
    ctx.artifacts.push({ type: 'screenshot', name: safeName, path: path.relative(ROOT, target).replace(/\\/g, '/') });
    return target;
  });
}

function attachPageMonitoring(ctx, page, pageId) {
  page.__s2Id = pageId;
  ctx.pages.push(page);
  page.on('pageerror', (error) => {
    ctx.pageErrors.push({ page: pageId, message: redactString(String(error && error.message ? error.message : error), ctx.secrets) });
  });
  page.on('console', (message) => {
    if (message.type() === 'error') ctx.consoleErrors.push({ page: pageId, text: redactString(message.text(), ctx.secrets) });
  });
  page.on('request', (request) => {
    request.__s2Started = Date.now();
    const url = request.url();
    if (/^(https?|wss?):/i.test(url)) {
      const origin = ctx.origin || '';
      if (origin && !url.startsWith(origin)) {
        ctx.externalRequests.push({ page: pageId, method: request.method(), url: redactString(url, ctx.secrets) });
      }
    }
  });
  page.on('websocket', (ws) => {
    const url = ws.url();
    if (ctx.origin && !url.startsWith(ctx.origin)) {
      ctx.externalRequests.push({ page: pageId, method: 'WS', url: redactString(url, ctx.secrets) });
    }
  });
  page.on('requestfailed', (request) => {
    const failure = request.failure();
    ctx.requestFailures.push({
      page: pageId,
      method: request.method(),
      url: redactString(request.url(), ctx.secrets),
      error: redactString(failure ? failure.errorText : 'unknown', ctx.secrets),
    });
  });
  page.on('download', (download) => {
    ctx.downloads.push({ page: pageId, suggestedFilename: download.suggestedFilename(), url: redactString(download.url(), ctx.secrets) });
    download.cancel().catch(() => {});
  });
  page.on('dialog', (dialog) => {
    ctx.dialogs.push({ page: pageId, type: dialog.type(), message: redactString(dialog.message(), ctx.secrets) });
    dialog.dismiss().catch(() => {});
  });
  page.on('popup', (popup) => {
    ctx.popups.push({ page: pageId, url: redactString(popup.url(), ctx.secrets) });
    popup.close().catch(() => {});
  });
  page.on('response', (response) => {
    const request = response.request();
    const url = response.url();
    if (!/^https?:/i.test(url)) return;
    if (ctx.origin && !url.startsWith(ctx.origin)) return;
    let pathname = url;
    try { pathname = new URL(url).pathname; } catch (_) { /* ignore */ }
    const entry = {
      page: pageId,
      url,
      path: pathname,
      method: request.method(),
      status: response.status(),
      contentType: response.headers()['content-type'] || '',
      startedAt: request.__s2Started || Date.now(),
      headersAt: Date.now(),
    };
    entry.latencyMs = entry.headersAt - entry.startedAt;
    ctx.network.push(entry);
    if (/\/api\/labs\/\d+\/rc-preview\/$/.test(entry.path)) {
      const preview = {
        ...entry,
        requestRaw: request.postData() || '',
        requestJson: null,
        bodyText: '',
        responseJson: null,
        done: false,
        error: null,
        finishedAt: null,
        totalMs: null,
      };
      try { preview.requestJson = preview.requestRaw ? JSON.parse(preview.requestRaw) : null; } catch (_) { preview.requestJson = { __parseError: true, raw: preview.requestRaw }; }
      ctx.previewLog.push(preview);
      preview.promise = response.text().then((text) => {
        preview.bodyText = text;
        try { preview.responseJson = JSON.parse(text); } catch (_) { preview.responseJson = null; }
        preview.finishedAt = Date.now();
        preview.totalMs = preview.finishedAt - preview.startedAt;
        preview.done = true;
      }).catch((error) => {
        preview.error = redactString(String(error && error.message ? error.message : error), ctx.secrets);
        preview.done = true;
      });
    }
    if (/\/api\/labs\/\d+\/measure\/$/.test(entry.path)) {
      const measure = { ...entry, requestRaw: request.postData() || '', requestJson: null, bodyText: '', responseJson: null, done: false, error: null, finishedAt: null, totalMs: null };
      try { measure.requestJson = measure.requestRaw ? JSON.parse(measure.requestRaw) : null; } catch (_) { measure.requestJson = { __parseError: true, raw: measure.requestRaw }; }
      ctx.measureLog.push(measure);
      measure.promise = response.text().then((text) => {
        measure.bodyText = text;
        try { measure.responseJson = JSON.parse(text); } catch (_) { measure.responseJson = null; }
        measure.finishedAt = Date.now();
        measure.totalMs = measure.finishedAt - measure.startedAt;
        measure.done = true;
      }).catch((error) => {
        measure.error = redactString(String(error && error.message ? error.message : error), ctx.secrets);
        measure.done = true;
      });
    }
  });
}

async function cleanupContext(ctx) {
  if (ctx.cleanupDone) return;
  ctx.cleanupDone = true;
  try {
    if (ctx.browser) await Promise.race([ctx.browser.close().catch(() => {}), sleep(2500)]);
  } catch (_) { /* best effort */ }
  if (ctx.browserProcess && ctx.browserProcess.pid) killPidTree(ctx.browserProcess.pid);
  if (ctx.server && ctx.server.proc && ctx.server.proc.pid) killPidTree(ctx.server.proc.pid);
  await sleep(250);
  try {
    if (ctx.server && ctx.server.log) {
      const text = redactString(ctx.server.log(), ctx.secrets);
      fs.writeFileSync(ctx.serverLogPath, text, 'utf8');
      ctx.artifacts.push({ type: 'log', name: 'server.log', path: path.relative(ROOT, ctx.serverLogPath).replace(/\\/g, '/') });
    }
  } catch (_) { /* best effort */ }
  if (!ctx.options.keepProfile) removeDirWithRetry(ctx.profileDir);
}

async function launchChrome(run, ctx, tools) {
  const env = { ...process.env };
  delete env.ELECTRON_RUN_AS_NODE;
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--no-proxy-server',
    '--remote-allow-origins=*',
    '--remote-debugging-port=0',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
    '--user-data-dir=' + ctx.profileDir,
    '--window-size=1366,768',
    '--force-device-scale-factor=1',
    '--autoplay-policy=user-gesture-required',
    'about:blank',
  ];
  const start = Date.now();
  const proc = spawn(tools.chrome, args, { stdio: 'ignore', windowsHide: true, env });
  ctx.browserProcess = proc;
  const portFile = path.join(ctx.profileDir, 'DevToolsActivePort');
  let ready = false;
  for (let i = 0; i < 200 && !ready; i += 1) {
    if (fs.existsSync(portFile)) {
      const content = fs.readFileSync(portFile, 'utf8').trim();
      if (content) ready = true;
      else await sleep(100);
    } else {
      if (proc.exitCode !== null) break;
      await sleep(100);
    }
  }
  if (!ready) throw new Error('Local Chrome did not expose a DevTools port for its temporary profile');
  const [debugPort] = fs.readFileSync(portFile, 'utf8').trim().split(/\r?\n/);
  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${debugPort}`);
  const context = browser.contexts()[0] || await browser.newContext();
  await context.addInitScript(installS2Spy);
  ctx.browser = browser;
  ctx.context = context;
  run.recordPhase('chrome.connect', Date.now() - start);
  return { browser, context, proc, debugPort };
}

/* -------------------------------------------------------------------------- */
/* HTTP / DB / page helpers                                                   */
/* -------------------------------------------------------------------------- */

async function demoPasswordFromLogin(page) {
  const code = await page.locator('#signin code').first().textContent({ timeout: 5000 }).catch(() => '');
  let password = (code || '').trim();
  if (!password) {
    const text = await page.locator('#signin').innerText().catch(() => '');
    const match = text.match(/Use\s+([^\s]+)\s+with\s+(?:either|the)\s+role/i);
    if (match) password = match[1].trim();
  }
  if (!password) throw new Error('Local demo password note is missing from the login screen');
  return password;
}

async function signIn(page, ctx, username, password) {
  await page.waitForSelector('#signin', { state: 'visible', timeout: 10000 });
  await page.locator('#username').fill(username);
  await page.locator('#password').fill(password);
  const responsePromise = page.waitForResponse((response) => {
    try { return new URL(response.url()).pathname === '/api/login/' && response.request().method() === 'POST'; } catch (_) { return false; }
  }, { timeout: 15000 });
  const submit = page.locator('#signin button[type="submit"], #signin button:not([type])').first();
  const [response] = await Promise.all([responsePromise, submit.click()]);
  if (response.status() !== 200) throw new Error(`Login for ${username} returned HTTP ${response.status()}`);
  await page.waitForFunction(() => {
    const header = document.getElementById('header');
    const main = document.getElementById('main');
    return header && header.textContent.trim().length > 0 && main && main.textContent.trim().length > 0 && !document.getElementById('signin');
  }, null, { timeout: 15000 });
  const token = await page.evaluate(() => {
    try {
      const raw = sessionStorage.getItem('account');
      if (!raw) return '';
      const parsed = JSON.parse(raw);
      return parsed && parsed.token ? String(parsed.token) : '';
    } catch (_) { return ''; }
  });
  if (token) ctx.secrets.push(token);
  return { status: response.status(), token };
}

async function getActiveToken(page) {
  return page.evaluate(() => {
    try {
      const raw = sessionStorage.getItem('account');
      if (!raw) return '';
      const parsed = JSON.parse(raw);
      return parsed && parsed.token ? String(parsed.token) : '';
    } catch (_) { return ''; }
  });
}

async function apiRequest(ctx, token, method, routePath, body) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const started = Date.now();
  const response = await fetch(`${ctx.baseUrl}${routePath}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(30000),
  });
  const text = await response.text();
  let json = null;
  try { json = JSON.parse(text); } catch (_) { /* non-JSON */ }
  return { status: response.status, contentType: response.headers.get('content-type') || '', text, json, durationMs: Date.now() - started };
}

function helperEnv(ctx) {
  return {
    ...(ctx.childEnv || process.env),
    SCOPE_HOME: ctx.scopeHome,
    DJANGO_SETTINGS_MODULE: 'scope.settings',
    PYTHONDONTWRITEBYTECODE: '1',
    PYTHONUTF8: '1',
  };
}

function dbSnapshot(ctx, tools, student, experimentId) {
  const script = [
    'import json, os, sys',
    'os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")',
    'import django; django.setup()',
    'from django.contrib.auth.models import User',
    'from lab.models import Experiment, Measurement, Session',
    'student, eid = sys.argv[1], int(sys.argv[2])',
    'exp = Experiment.objects.filter(pk=eid).first()',
    'sessions = Session.objects.filter(student__username=student, lab_id=eid)',
    'measurements = Measurement.objects.filter(session__student__username=student, session__lab_id=eid).order_by("id")',
    'print(json.dumps({"experiment_count": Experiment.objects.count(), "user_count": User.objects.count(), "experiment": None if exp is None else {"id": exp.pk, "title": exp.title, "mode": exp.mode, "published": exp.published, "grouped": exp.grouped}, "session_count": sessions.count(), "measurement_count": measurements.count(), "measurements": [{"idx": m.idx, "value": m.value, "status": m.status} for m in measurements], "other_measurements": Measurement.objects.exclude(session__student__username=student, session__lab_id=eid).count()}))',
  ].join('\n');
  const result = spawnSync(tools.python, ['-c', script, student, String(experimentId)], {
    cwd: ROOT, env: helperEnv(ctx), encoding: 'utf8', timeout: 30000, windowsHide: true, maxBuffer: 4 * 1024 * 1024,
  });
  if (result.status !== 0) throw new Error(`DB snapshot helper failed: ${redactString(result.stderr || result.stdout || result.error, ctx.secrets)}`);
  return JSON.parse(result.stdout);
}

async function waitForAppReady(page, ctx, timeoutMs = 12000) {
  await page.goto(`${ctx.baseUrl}/classic/`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForSelector('#signin', { state: 'visible', timeout: timeoutMs });
}

async function pageVisible(page, selector) {
  return page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el) return false;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]') && el.getAttribute('aria-hidden') !== 'true';
  }, selector).catch(() => false);
}

async function waitForPreviewEntry(ctx, start, predicate, timeoutMs = 8000, label = 'rc-preview request') {
  return waitUntil(() => {
    for (let i = start; i < ctx.previewLog.length; i += 1) {
      const entry = ctx.previewLog[i];
      if (entry && entry.requestJson && predicate(entry.requestJson)) return entry;
    }
    return null;
  }, timeoutMs, label, 40);
}

async function validatePreviewEntry(ctx, tools, entry, label, expected = {}) {
  assert(entry, `No real preview response captured for ${label}`);
  await entry.promise;
  assert(!entry.error, `Preview response error for ${label}: ${entry.error}`);
  assert(entry.status === 200, `Preview HTTP ${entry.status} for ${label}`, { status: entry.status });
  assert(entry.method === 'POST', `Preview method ${entry.method} for ${label}`);
  let pathname = '';
  try { pathname = new URL(entry.url).pathname; } catch (_) { /* ignore */ }
  assert(pathname === `/api/labs/${ctx.rcId}/rc-preview/`, `Preview URL ${pathname} does not target the RC preview endpoint`);
  assert(entry.url.startsWith(ctx.origin), `Preview URL is not the real local Django origin: ${entry.url}`);
  assert(/application\/json/i.test(entry.contentType), `Preview content-type is not JSON: ${entry.contentType}`);
  const body = entry.requestJson;
  assert(body && typeof body === 'object' && !Array.isArray(body), `Preview request body is not JSON object for ${label}`);
  const allowed = new Set(['resistance_ohm', 'frequency_hz', 'reading_vpp']);
  const extraKeys = Object.keys(body).filter((key) => !allowed.has(key));
  assert(extraKeys.length === 0, `Preview body has unexpected keys ${extraKeys.join(',')}`, body);
  assert(isFiniteNumber(body.resistance_ohm) && body.resistance_ohm >= R_MIN && body.resistance_ohm <= R_MAX, `Preview resistance invalid: ${body.resistance_ohm}`);
  assert(isFiniteNumber(body.frequency_hz) && body.frequency_hz >= F_MIN && body.frequency_hz <= F_MAX, `Preview frequency invalid: ${body.frequency_hz}`);
  const reading = body.reading_vpp === undefined ? null : body.reading_vpp;
  assert(reading === null || (isFiniteNumber(reading) && reading >= 0 && reading <= 100), `Preview reading invalid: ${reading}`);
  if ('resistance_ohm' in expected) assert(isClose(body.resistance_ohm, expected.resistance_ohm, 0, 1e-6), `Preview R ${body.resistance_ohm} != ${expected.resistance_ohm} for ${label}`);
  if ('frequency_hz' in expected) assert(isClose(body.frequency_hz, expected.frequency_hz, 0, 1e-6), `Preview f ${body.frequency_hz} != ${expected.frequency_hz} for ${label}`);
  if ('reading_vpp' in expected) {
    if (expected.reading_vpp === null) assert(reading === null, `Expected preview (null reading) for ${label}, got ${reading}`);
    else assert(isFiniteNumber(reading) && Math.abs(reading - expected.reading_vpp) <= 0.02, `Preview reading ${reading} != ${expected.reading_vpp} for ${label}`);
  }
  if (expected.reading_vpp === null || expected.reading_vpp === undefined) {
    const issues = validatePreviewResponse(entry.responseJson, body.resistance_ohm, body.frequency_hz, reading);
    assert(issues.length === 0, `Preview payload invalid for ${label}: ${issues.join('; ')}`, { issues, body: entry.responseJson });
  } else {
    const response = entry.responseJson;
    assert(response && typeof response === 'object', `Preview response not JSON for ${label}`);
    assert(isFiniteNumber(response.output_vpp), 'checked response lacks output_vpp');
    assert(typeof response.verdict === 'string' && response.verdict !== 'preview', `checked response should return a verdict, got ${response.verdict}`);
  }
  return { request: body, response: entry.responseJson };
}

async function ensureHome(page, ctx, timeout = 12000) {
  if (await pageVisible(page, '[data-s1="home"]')) return;
  if (await pageVisible(page, '[data-s1="workspace"]')) {
    const link = page.locator('[data-s1="home-link"]').first();
    if (await link.count() && await link.isVisible().catch(() => false)) {
      await link.click();
      await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout });
      return;
    }
  }
  const back = page.locator('#main button').filter({ hasText: /All experiments|My labs|Back to/i }).first();
  if (await back.count() && await back.isVisible().catch(() => false)) {
    await back.click();
    await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout });
    return;
  }
  await page.goto(`${ctx.baseUrl}/classic/`, { waitUntil: 'domcontentloaded' });
  if (await page.locator('#signin').isVisible().catch(() => false)) {
    const pw = await demoPasswordFromLogin(page);
    if (!ctx.secrets.includes(pw)) ctx.secrets.push(pw);
    await signIn(page, ctx, 'student', pw);
  }
  await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout });
}

async function openWorkspace(page, ctx, label = 'workspace open') {
  await ensureHome(page, ctx);
  const start = ctx.previewLog.length;
  await page.locator('[data-open-lab="rc-lowpass"]').first().click();
  await page.waitForSelector('[data-s1="workspace"]', { state: 'visible', timeout: 12000 });
  let entry = null;
  try {
    entry = await waitForPreviewEntry(ctx, start, (body) => isClose(body.resistance_ohm, 1000, 0, 1e-6) && isClose(body.frequency_hz, 1000, 0, 1e-6) && (body.reading_vpp ?? null) === null, 6000, `${label} nominal preview`);
  } catch (_) { /* caller reports missing preview */ }
  await sleep(140);
  return { start, entry };
}

async function readToolsState(page) {
  return page.evaluate(() => {
    const visible = (el) => {
      if (!el) return false;
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]') && el.getAttribute('aria-hidden') !== 'true';
    };
    const hook = document.querySelector('[data-s2="tools"]');
    if (!hook) return { exists: false, hookVisible: false, expanded: false, tabsVisible: 0, panelsVisible: [] };
    const isControl = (el) => Boolean(el && el.matches && el.matches('button, summary, [role="button"], a[href]'));
    let control = null;
    let direct = false;
    if (isControl(hook) && visible(hook)) {
      control = hook;
      direct = true;
    } else {
      const inner = [...hook.querySelectorAll('summary, button, [role="button"], a[href]')].find((el) => visible(el));
      if (inner) control = inner;
      else if (visible(hook) && isControl(hook)) { control = hook; direct = true; }
    }
    if (control) control.setAttribute('data-s2-qa-toggle', '1');
    const panelsVisible = [...document.querySelectorAll('[data-s2^="panel-"]')].filter(visible).map((el) => el.getAttribute('data-s2'));
    const tabsVisible = [...document.querySelectorAll('[data-s2^="tab-"]')].filter(visible).length;
    const details = hook.tagName.toLowerCase() === 'details' ? hook : hook.querySelector('details');
    const expanded = Boolean(
      (control && control.getAttribute('aria-expanded') === 'true')
      || (details && details.open)
      || panelsVisible.length > 0
      || tabsVisible > 0
      || hook.getAttribute('aria-expanded') === 'true'
    );
    return {
      exists: true,
      hookVisible: visible(hook),
      hookTag: hook.tagName.toLowerCase(),
      direct,
      controlTag: control ? control.tagName.toLowerCase() : '',
      controlName: control ? (control.getAttribute('aria-label') || control.innerText || control.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120) : '',
      ariaExpanded: control ? control.getAttribute('aria-expanded') : null,
      detailsOpen: Boolean(details && details.open),
      expanded,
      tabsVisible,
      panelsVisible,
    };
  });
}

async function toggleTools(page) {
  await readToolsState(page);
  const loc = page.locator('[data-s2-qa-toggle="1"]').first();
  if (!(await loc.count()) || !(await loc.isVisible().catch(() => false))) return false;
  await loc.scrollIntoViewIfNeeded().catch(() => {});
  await loc.click();
  await sleep(160);
  return true;
}

async function setToolsOpen(page, wantOpen) {
  const info = await readToolsState(page);
  if (!info.exists) return { ok: false, reason: 'missing hook', state: info };
  if (info.expanded === wantOpen) return { ok: true, state: info, clicked: false };
  const clicked = await toggleTools(page);
  if (!clicked) return { ok: false, reason: 'no visible disclosure control', state: await readToolsState(page) };
  await waitUntil(async () => (await readToolsState(page)).expanded === wantOpen, 2500, `Practice tools ${wantOpen ? 'open' : 'closed'}`, 50).catch(() => {});
  const after = await readToolsState(page);
  return { ok: after.expanded === wantOpen, state: after, clicked: true };
}

async function readPanels(page) {
  return page.evaluate(() => {
    const visible = (el) => {
      if (!el) return false;
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]') && el.getAttribute('aria-hidden') !== 'true';
    };
    const keys = ['coach', 'challenge', 'compare', 'recap'];
    const tabs = {};
    const panels = {};
    const roots = {};
    for (const key of keys) {
      const tab = document.querySelector(`[data-s2="tab-${key}"]`);
      const panel = document.querySelector(`[data-s2="panel-${key}"]`);
      const root = document.querySelector(`[data-s2="${key}"]`);
      tabs[key] = {
        exists: Boolean(tab),
        visible: visible(tab),
        tag: tab ? tab.tagName.toLowerCase() : '',
        name: tab ? (tab.getAttribute('aria-label') || tab.innerText || tab.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 100) : '',
        tabIndex: tab ? tab.tabIndex : null,
        role: tab ? tab.getAttribute('role') : null,
        ariaSelected: tab ? tab.getAttribute('aria-selected') : null,
      };
      panels[key] = {
        exists: Boolean(panel),
        visible: visible(panel),
        hidden: panel ? Boolean(panel.hidden) : null,
        ariaHidden: panel ? panel.getAttribute('aria-hidden') : null,
      };
      roots[key] = {
        exists: Boolean(root),
        visible: visible(root),
        inPanel: Boolean(root && panel && panel.contains(root)),
        mountToken: root ? root.__s2MountToken || null : null,
      };
    }
    return { tabs, panels, roots, visiblePanels: keys.filter((key) => panels[key].visible), visibleTabs: keys.filter((key) => tabs[key].visible) };
  });
}

async function activateTab(page, key, mode = 'click') {
  const loc = page.locator(`[data-s2="tab-${key}"]`).first();
  assert(await loc.count() && await loc.isVisible().catch(() => false), `Tab [data-s2="tab-${key}"] is not visible`);
  if (mode === 'keyboard') {
    await loc.focus();
    await page.keyboard.press(key === 'challenge' ? 'Space' : 'Enter');
  } else {
    await loc.click();
  }
  await waitUntil(async () => (await readPanels(page)).panels[key].visible, 2500, `panel-${key} visible`, 50).catch(() => {});
  await sleep(160);
}

async function readFocusInfo(page) {
  return page.evaluate(() => {
    const el = document.activeElement;
    if (!el) return { exists: false };
    const cs = getComputedStyle(el);
    const outline = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth || '0') >= 1.5 && cs.outlineColor !== 'rgba(0, 0, 0, 0)';
    const shadow = Boolean(cs.boxShadow && cs.boxShadow !== 'none');
    let ancestorIndicator = false;
    for (let node = el.parentElement, depth = 0; node && depth < 4; node = node.parentElement, depth += 1) {
      const pcs = getComputedStyle(node);
      if ((pcs.outlineStyle !== 'none' && parseFloat(pcs.outlineWidth || '0') >= 1.5 && pcs.outlineColor !== 'rgba(0, 0, 0, 0)') || (pcs.boxShadow && pcs.boxShadow !== 'none')) {
        ancestorIndicator = true;
        break;
      }
    }
    const r = el.getBoundingClientRect();
    return {
      exists: true,
      tag: el.tagName.toLowerCase(),
      s2: el.getAttribute('data-s2') || '',
      visible: r.width > 0 && r.height > 0,
      connected: el.isConnected,
      outline,
      shadow,
      ancestorIndicator,
    };
  });
}

async function overflowReport(page) {
  return page.evaluate(() => {
    const vw = window.innerWidth;
    const doc = document.documentElement;
    const offenders = [];
    for (const el of document.querySelectorAll('body *')) {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      if (r.width <= 0 || r.height <= 0 || cs.display === 'none' || cs.visibility === 'hidden' || el.closest('[hidden]')) continue;
      if (r.right > vw + 1.5 || r.left < -1.5) {
        offenders.push({ tag: el.tagName.toLowerCase(), id: el.id || '', cls: typeof el.className === 'string' ? el.className.slice(0, 50) : '', left: Math.round(r.left), right: Math.round(r.right), width: Math.round(r.width) });
        if (offenders.length >= 8) break;
      }
    }
    return { innerWidth: vw, clientWidth: doc.clientWidth, scrollWidth: doc.scrollWidth, horizontalOverflow: doc.scrollWidth > vw + 1, offenders };
  });
}

async function inspectTargets(page, rootSelectors) {
  return page.evaluate((selectors) => {
    const roots = selectors.map((sel) => [...document.querySelectorAll(sel)]).flat().filter(Boolean);
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]') && el.getAttribute('aria-hidden') !== 'true';
    };
    const seen = new Set();
    const out = [];
    for (const root of roots) {
      const list = [root, ...root.querySelectorAll('button, input, select, textarea, a[href], [role="button"], summary')];
      for (const el of list) {
        if (seen.has(el)) continue;
        seen.add(el);
        if (!el.matches || !el.matches('button, input, select, textarea, a[href], [role="button"], summary')) continue;
        if (!visible(el) || el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
        const r = el.getBoundingClientRect();
        out.push({
          tag: el.tagName.toLowerCase(),
          s1: el.getAttribute('data-s1') || '',
          s2: el.getAttribute('data-s2') || '',
          name: (el.getAttribute('aria-label') || el.innerText || el.textContent || el.getAttribute('name') || '').replace(/\s+/g, ' ').trim().slice(0, 80),
          width: Math.round(r.width * 100) / 100,
          height: Math.round(r.height * 100) / 100,
        });
      }
    }
    return out;
  }, rootSelectors);
}

async function touchTap(page, ctx, selector) {
  const cdp = ctx.touchCdp || await ctx.context.newCDPSession(page);
  ctx.touchCdp = cdp;
  const locator = page.locator(selector).first();
  await locator.scrollIntoViewIfNeeded();
  await sleep(50);
  const box = await locator.boundingBox();
  assert(box && box.width > 0 && box.height > 0, `Cannot touch target ${selector}: no bounding box`);
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y, radiusX: 2, radiusY: 2, force: 1, id: 1 }] });
  await sleep(60);
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  await sleep(180);
}

async function changeSetting(page, ctx, field, value, expectedR, expectedF) {
  const sel = field === 'r' ? '[data-s1="r"]' : '[data-s1="hz"]';
  const loc = page.locator(sel).first();
  assert(await loc.count() && await loc.isVisible().catch(() => false), `Setting control ${sel} is not visible`);
  const start = ctx.previewLog.length;
  await loc.click();
  await loc.fill(String(value));
  await loc.press('Enter');
  const entry = await waitForPreviewEntry(ctx, start, (body) => isClose(body.resistance_ohm, expectedR, 0, 1e-6) && isClose(body.frequency_hz, expectedF, 0, 1e-6) && (body.reading_vpp ?? null) === null, 8000, `${field}=${value} preview`);
  await entry.promise;
  await sleep(80);
  return entry;
}

async function checkReading(page, ctx, value, expectedR, expectedF, mode = 'enter') {
  const reading = page.locator('[data-s1="reading"]').first();
  assert(await reading.count() && await reading.isVisible().catch(() => false), 'Reading input [data-s1="reading"] is not visible');
  const start = ctx.previewLog.length;
  await reading.click();
  await reading.fill(String(value));
  if (mode === 'enter') await reading.press('Enter');
  else {
    const checkBtn = page.locator('[data-s1="check"]').first();
    await checkBtn.click();
  }
  const entry = await waitForPreviewEntry(ctx, start, (body) => isClose(body.resistance_ohm, expectedR, 0, 1e-6) && isClose(body.frequency_hz, expectedF, 0, 1e-6) && isFiniteNumber(body.reading_vpp) && Math.abs(body.reading_vpp - value) <= 0.02, 8000, `check ${value} Vpp`);
  await entry.promise;
  const expectedVerdict = entry.responseJson && entry.responseJson.verdict;
  if (expectedVerdict) {
    await page.waitForFunction((verdict) => document.querySelector('[data-s1="result"]')?.getAttribute('data-verdict') === verdict, expectedVerdict, { timeout: 5000 }).catch(() => {});
  }
  await sleep(140);
  return entry;
}

async function readWorkspaceState(page) {
  return page.evaluate(() => {
    const r = document.querySelector('[data-s1="r"]');
    const hz = document.querySelector('[data-s1="hz"]');
    const reading = document.querySelector('[data-s1="reading"]');
    const result = document.querySelector('[data-s1="result"]');
    const historyRows = [...document.querySelectorAll('[data-s1="history"] .s1w-history-row')].map((row) => (row.innerText || row.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 180));
    const save = document.querySelector('[data-s1="save"]');
    let saveVisible = false;
    if (save) {
      const rect = save.getBoundingClientRect();
      const cs = getComputedStyle(save);
      saveVisible = rect.width > 0 && rect.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !save.closest('[hidden]') && save.getAttribute('aria-disabled') !== 'true';
    }
    return {
      r: r ? r.value : null,
      hz: hz ? hz.value : null,
      reading: reading ? reading.value : null,
      verdict: result ? result.getAttribute('data-verdict') : null,
      resultText: result ? (result.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 260) : '',
      historyRows,
      saveExists: Boolean(save),
      saveVisible,
      historyCount: document.querySelectorAll('[data-s1="history"] .s1w-history-row').length,
    };
  });
}

async function interactWithModule(page, ctx, key) {
  const rootSel = `[data-s2="${key}"]`;
  const before = await page.evaluate((sel) => {
    const root = document.querySelector(sel);
    const spy = window.__s2Spy;
    const rec = spy && spy.modules && spy.modules[sel.match(/coach|challenge|compare|recap/)[0]] && spy.modules[sel.match(/coach|challenge|compare|recap/)[0]].records.slice(-1)[0];
    return {
      exists: Boolean(root),
      text: root ? (root.innerText || root.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 400) : '',
      controls: root ? [...root.querySelectorAll('button, [role="button"], summary, input, select, textarea')].filter((el) => {
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]') && !el.disabled && el.getAttribute('aria-disabled') !== 'true';
      }).map((el, i) => ({ index: i, tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(), role: el.getAttribute('role') || '', name: (el.getAttribute('aria-label') || el.innerText || el.textContent || el.getAttribute('name') || '').replace(/\s+/g, ' ').trim().slice(0, 100), min: el.getAttribute('min'), max: el.getAttribute('max'), value: el.value ?? '' })) : [],
      bridgeCount: rec ? rec.bridgeCalls.length : 0,
      updateCount: rec ? rec.updateCount : 0,
    };
  }, rootSel);
  const outcome = { key, clicked: 0, typed: 0, selected: 0, interactions: [], controls: before.controls.length, textSample: before.text.slice(0, 160), speechBefore: ctx.pageErrors.length };
  if (!before.exists) return outcome;
  // Tag controls in DOM for real Playwright interaction.
  await page.evaluate(({ key: moduleKey, rootSelector }) => {
    const root = document.querySelector(rootSelector);
    if (!root) return;
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]') && !el.disabled && el.getAttribute('aria-disabled') !== 'true';
    };
    root.querySelectorAll('[data-s2-qa-control]').forEach((el) => el.removeAttribute('data-s2-qa-control'));
    [...root.querySelectorAll('button, [role="button"], summary, input, select, textarea')].filter(visible).forEach((el, i) => {
      el.setAttribute('data-s2-qa-control', `${moduleKey}-${i}`);
    });
  }, { key, rootSelector: rootSel });
  const controls = before.controls;
  const clickable = controls.filter((c) => ['button', 'summary'].includes(c.tag) || c.tag === 'input' && ['checkbox', 'radio', 'submit', 'button'].includes(c.type) || c.role === 'button');
  const selectable = controls.filter((c) => c.tag === 'select');
  const typable = controls.filter((c) => (c.tag === 'input' && ['text', 'number', 'search', 'range', ''].includes(c.type)) || c.tag === 'textarea');
  const order = [...clickable, ...selectable, ...typable].slice(0, 4);
  for (const ctl of order) {
    const sel = `[data-s2-qa-control="${key}-${ctl.index}"]`;
    const loc = page.locator(sel).first();
    if (!(await loc.count()) || !(await loc.isVisible().catch(() => false))) continue;
    await page.evaluate((moduleKey) => { if (window.__s2Spy) window.__s2Spy.lastInteractionModule = moduleKey; }, key);
    try {
      if (clickable.includes(ctl)) {
        await loc.scrollIntoViewIfNeeded().catch(() => {});
        await loc.click({ timeout: 3000 });
        outcome.clicked += 1;
        outcome.interactions.push({ kind: 'click', name: ctl.name, tag: ctl.tag });
      } else if (selectable.includes(ctl)) {
        const options = await loc.locator('option').evaluateAll((els) => els.map((el) => el.value).filter((v) => v !== ''));
        if (options.length) {
          await loc.selectOption(options[0]);
          outcome.selected += 1;
          outcome.interactions.push({ kind: 'select', name: ctl.name, value: options[0] });
        }
      } else if (typable.includes(ctl)) {
        const min = Number(ctl.min);
        const max = Number(ctl.max);
        const value = (Number.isFinite(min) && Number.isFinite(max) && min <= 1000 && 1000 <= max) ? 1000 : (Number.isFinite(min) && Number.isFinite(max) ? String((min + max) / 2) : '1000');
        await loc.fill(String(value));
        if (ctl.tag === 'input' && ctl.type === 'number') await loc.press('Enter').catch(() => {});
        outcome.typed += 1;
        outcome.interactions.push({ kind: 'type', name: ctl.name, value: String(value) });
      }
    } catch (error) {
      outcome.interactions.push({ kind: 'skipped', name: ctl.name, reason: redactString(error.message || error, ctx.secrets).slice(0, 120) });
    }
    await sleep(160);
    if (!(await page.locator(rootSel).first().isVisible().catch(() => false))) break;
  }
  await page.evaluate(() => { if (window.__s2Spy) window.__s2Spy.lastInteractionModule = null; });
  await sleep(180);
  outcome.totalInteractions = outcome.clicked + outcome.typed + outcome.selected;
  return outcome;
}

async function readModuleSnapshots(page) {
  const spy = await readSpy(page);
  const out = {};
  for (const key of MODULE_KEYS) {
    const mod = spy && spy.modules ? spy.modules[key] : null;
    const rec = mod && mod.records && mod.records.length ? mod.records[mod.records.length - 1] : null;
    out[key] = {
      record: rec,
      latest: rec && rec.updates && rec.updates.length ? rec.updates[rec.updates.length - 1] : null,
      updateCount: rec ? rec.updateCount : 0,
      bridgeCalls: rec ? rec.bridgeCalls.slice() : [],
      destroyCalls: rec ? rec.destroyCalls : 0,
    };
  }
  return { spy, modules: out };
}

/* -------------------------------------------------------------------------- */
/* Integrated run                                                             */
/* -------------------------------------------------------------------------- */

class Run {
  constructor(ctx) {
    this.ctx = ctx;
    this.checks = [];
    this.phaseTimings = [];
    this.notes = [];
    this.see = new Map();
  }

  recordPhase(name, durationMs, extra = {}) {
    this.phaseTimings.push({ name, durationMs: Math.round(durationMs * 100) / 100, ...extra });
  }

  note(text) {
    this.notes.push(redactString(text, this.ctx.secrets));
  }

  async check(id, fn) {
    if (this.see.has(id)) throw new Error(`duplicate check id ${id}`);
    const started = Date.now();
    try {
      const detail = await fn();
      const entry = { id, status: 'pass', durationMs: Date.now() - started };
      if (detail !== undefined) entry.detail = redactDeep(detail, this.ctx.secrets);
      this.checks.push(entry);
      this.see.set(id, entry);
      console.log(`ok   ${id}${detail && detail.summary ? ` — ${redactString(detail.summary, this.ctx.secrets)}` : ''}`);
      return entry;
    } catch (error) {
      const entry = { id, status: 'fail', durationMs: Date.now() - started, error: redactString(error && error.message ? error.message : String(error), this.ctx.secrets) };
      if (error && error.details !== undefined) entry.details = redactDeep(error.details, this.ctx.secrets);
      this.checks.push(entry);
      this.see.set(id, entry);
      console.log(`FAIL ${id} — ${entry.error}`);
      return entry;
    }
  }

  block(id, reason, details) {
    if (this.see.has(id)) return;
    const entry = { id, status: 'blocked', durationMs: 0, error: `blocked: ${redactString(reason, this.ctx.secrets)}` };
    if (details !== undefined) entry.details = redactDeep(details, this.ctx.secrets);
    this.checks.push(entry);
    this.see.set(id, entry);
    console.log(`BLOCK ${id} — ${entry.error}`);
  }
}

async function runIntegrated(run, ctx, tools, page) {
  const evidence = ctx.evidence;
  const state = {
    modulesAvailable: false,
    missing: null,
    toolsOpen: false,
    studentToken: '',
    password: '',
    mountsVisited: new Set(),
    interactions: {},
    baselinePreview: null,
    explicitSaved: false,
  };
  await waitForAppReady(page, ctx);
  await page.setViewportSize({ width: 1366, height: 768 });
  await sleep(200);

  await run.check('s2.student_signin_role', async () => {
    const password = await demoPasswordFromLogin(page);
    ctx.secrets.push(password);
    const demoPassword = password;
    const login = await signIn(page, ctx, 'student', demoPassword);
    state.studentToken = login.token;
    assert(login.token, 'Student account token missing after UI login');
    const header = await page.evaluate(() => (document.getElementById('header')?.innerText || '').replace(/\s+/g, ' ').trim());
    assert(/student/i.test(header), `Student identity missing in header: ${header.slice(0, 120)}`);
    assert(/sign out/i.test(header), 'Sign out control missing after student sign-in');
    await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 12000 });
    const openers = await page.evaluate(() => [...document.querySelectorAll('[data-open-lab]')].filter((el) => {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]');
    }).map((el) => el.getAttribute('data-open-lab')));
    assert(openers.includes('rc-lowpass'), `RC low-pass opener missing on student home: ${JSON.stringify(openers)}`);
    await recordShot(ctx, page, 's2-student-home-1366.png');
    return { summary: 'real student UI login on fresh isolated DB; featured RC opener visible', header: redactString(header, ctx.secrets) };
  });

  await run.check('s2.home_has_no_modules_outside_workspace', async () => {
    const info = await page.evaluate(() => {
      const visible = (el) => {
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]');
      };
      const moduleRoots = [...document.querySelectorAll('[data-s2="coach"], [data-s2="challenge"], [data-s2="compare"], [data-s2="recap"]')].filter(visible).length;
      const toolsVisible = [...document.querySelectorAll('[data-s2="tools"]')].filter(visible).length;
      const anyS2Visible = [...document.querySelectorAll('[data-s2]')].filter(visible).map((el) => el.getAttribute('data-s2'));
      return { moduleRoots, toolsVisible, anyS2Visible };
    });
    assert(info.moduleRoots === 0, `Module roots visible outside workspace on home: ${info.moduleRoots}`);
    assert(info.toolsVisible === 0, `Practice tools visible outside workspace on home: ${info.toolsVisible}`);
    assert(info.anyS2Visible.length === 0, `S2 hooks visible on home: ${JSON.stringify(info.anyS2Visible)}`);
    return { summary: 'no S2 module/tools hooks visible on the student home' };
  });

  await run.check('s2.baseline_workspace_and_preview', async () => {
    const catalog = await apiRequest(ctx, state.studentToken, 'GET', '/api/labs/');
    assert(catalog.status === 200 && catalog.json && Array.isArray(catalog.json.items), `Catalog API failed HTTP ${catalog.status}`);
    const rc = catalog.json.items.find((item) => item.kind === 'experiment' && item.showcase_key === 'rc-lowpass');
    assert(rc, 'Catalog lacks canonical rc-lowpass showcase item');
    ctx.rcId = rc.id;
    const detail = await apiRequest(ctx, state.studentToken, 'GET', `/api/labs/${ctx.rcId}/`);
    assert(detail.status === 200 && detail.json, `RC detail failed HTTP ${detail.status}`);
    ctx.rcDetail = detail.json;
    ctx.vppIdx = Array.isArray(detail.json.readings) ? detail.json.readings.findIndex((field) => field.metric === 'vpp') : -1;
    assert(ctx.vppIdx >= 0, 'RC detail lacks vpp reading index');
    const open = await openWorkspace(page, ctx, 'student baseline');
    await validatePreviewEntry(ctx, tools, open.entry, 'initial nominal preview', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
    assert(open.entry, 'Opening RC did not issue a real nominal preview request');
    const controls = await page.evaluate(() => {
      const visible = (sel) => {
        const el = document.querySelector(sel);
        if (!el) return false;
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]');
      };
      return {
        workspace: visible('[data-s1="workspace"]'),
        r: document.querySelector('[data-s1="r"]')?.value,
        hz: document.querySelector('[data-s1="hz"]')?.value,
        reading: document.querySelector('[data-s1="reading"]')?.value,
        check: visible('[data-s1="check"]'),
        reset: visible('[data-s1="reset"]'),
        result: visible('[data-s1="result"]'),
        instruments: document.querySelectorAll('[data-s1="instruments"]').length,
        scope: document.querySelectorAll('[data-s1="scope"]').length,
      };
    });
    assert(controls.workspace && controls.check && controls.reset && controls.result, `Baseline S1 workspace controls unavailable: ${JSON.stringify(controls)}`);
    assert(controls.r === '1000' && controls.hz === '1000' && controls.reading === '', `Workspace initial controls not nominal: ${JSON.stringify(controls)}`);
    state.baselinePreview = open.entry.responseJson;
    await recordShot(ctx, page, 's2-workspace-neutral-1366.png');
    evidence.baseline = { output_vpp: open.entry.responseJson.output_vpp, cutoff_hz: open.entry.responseJson.cutoff_hz, previewMs: open.entry.totalMs, rcId: ctx.rcId };
    return { summary: `real S1 workspace opens on fresh DB with real preview HTTP 200 (${open.entry.responseJson.output_vpp.toFixed(3)} Vpp)`, output_vpp: open.entry.responseJson.output_vpp };
  });

  await run.check('s2.assets_loaded', async () => {
    await sleep(250);
    const loaded = new Map(ctx.network.filter((item) => item.path.startsWith('/static/')).map((item) => [item.path, item.status]));
    const assets = {};
    for (const asset of S2_ASSETS) assets[asset] = loaded.get(asset) || 0;
    const missing = S2_ASSETS.filter((asset) => assets[asset] !== 200);
    evidence.assets = assets;
    assert(missing.length === 0, `Missing S2 module assets (HTTP not 200): ${missing.join(', ')} — modules 02-05 are not present on this isolated branch`, { missing, assets });
    return { summary: 'all eight S2 module JS/CSS assets loaded HTTP 200', assets };
  });

  let spySnapshot = await readSpy(page);
  const moduleExports = {};
  for (const key of MODULE_KEYS) {
    const mod = spySnapshot && spySnapshot.modules ? spySnapshot.modules[key] : null;
    moduleExports[key] = mod && mod.exports ? { present: true, keys: mod.exports.keys, mountType: mod.exports.mountType } : { present: false };
  }
  const hooksPresence = await page.evaluate((hooks) => {
    const out = {};
    for (const hook of hooks) out[hook] = Boolean(document.querySelector(`[data-s2="${hook}"]`));
    return out;
  }, S2_REQUIRED_HOOKS);
  // Module root hooks only appear after a module mounts on first tab visit;
  // host tool/tab/panel hooks are verified again after opening the disclosure.
  const hooksForEarlyReport = Object.fromEntries(S2_REQUIRED_HOOKS.map((hook) => [hook, ['coach', 'challenge', 'compare', 'recap'].includes(hook) ? true : hooksPresence[hook]]));
  state.missing = missingContractReport({ assets: evidence.assets || {}, moduleExports, hooks: hooksForEarlyReport });
  state.modulesAvailable = Boolean(spySnapshot && MODULE_KEYS.every((key) => spySnapshot.modules[key] && spySnapshot.modules[key].records.length > 0));

  await run.check('s2.modules_present_exact_interface', async () => {
    spySnapshot = await readSpy(page);
    const globals = await page.evaluate(() => {
      const out = {};
      for (const [key, globalName] of [['coach', 'ScopeCoach'], ['challenge', 'ScopeChallenge'], ['compare', 'ScopeCompare'], ['recap', 'ScopeRecap']]) {
        const value = window[globalName];
        out[key] = value == null ? null : { keys: Object.keys(value).sort(), mountType: typeof value.mount };
      }
      return out;
    });
    const moduleExportsNow = {};
    for (const key of MODULE_KEYS) {
      const mod = spySnapshot && spySnapshot.modules ? spySnapshot.modules[key] : null;
      moduleExportsNow[key] = mod && mod.exports ? { present: true, keys: mod.exports.keys, mountType: mod.exports.mountType } : { present: false };
    }
    const hooksForModuleCheck = Object.fromEntries(S2_REQUIRED_HOOKS.map((hook) => [hook, hook === 'tools' ? hooksPresence.tools : true]));
    const report = missingContractReport({ assets: evidence.assets || {}, moduleExports: moduleExportsNow, hooks: hooksForModuleCheck });
    evidence.moduleReadiness = { report, globals, exports: moduleExportsNow, hooksPresence };
    assert(report.ok, `S2 interface contract incomplete: missing globals=[${report.missingGlobals.join(', ')}] badExports=${JSON.stringify(report.badExports)} missingHooks=[${report.missingHooks.join(', ')}]`, report);
    for (const key of MODULE_KEYS) {
      const mod = spySnapshot.modules[key];
      assert(mod.assignments >= 1 && mod.exportsRawKeys && mod.exportsRawKeys.length === 1 && mod.exportsRawKeys[0] === 'mount', `${MODULES[key].globalName} must export exactly one object {mount}, got assignments=${mod.assignments} keys=${JSON.stringify(mod.exportsRawKeys)}`);
    }
    return { summary: 'all four modules export exactly {mount} via their window.Scope* globals; all S2 host hooks present', globals };
  });

  await run.check('s2.tools_closed_by_default', async () => {
    spySnapshot = await readSpy(page);
    const info = await readToolsState(page);
    const problems = toolStateProblems(info);
    const mountedBefore = MODULE_KEYS.filter((key) => spySnapshot && spySnapshot.modules[key] && spySnapshot.modules[key].records.length > 0).length;
    if (mountedBefore > 0) problems.push(`${mountedBefore} module(s) mounted before the tools disclosure was opened`);
    const speech = speechProblems(spySnapshot ? spySnapshot.speech : [], null);
    for (const issue of speech) problems.push(issue);
    evidence.toolsClosed = { info, mountedBefore, speechCount: spySnapshot ? spySnapshot.speech.length : 0 };
    assert(problems.length === 0, `Initial Practice tools state violates S2 contract: ${problems.join('; ')}`, { info, mountedBefore, problems });
    return { summary: 'Practice tools disclosure exists, is closed initially, no panels/tabs visible, no module mounted, no auto-speech', info };
  });

  await run.check('s2.tools_open_and_four_tabs', async () => {
    const opened = await setToolsOpen(page, true);
    assert(opened.ok, `Could not open Practice tools disclosure: ${opened.reason || JSON.stringify(opened.state)}`, opened.state);
    state.toolsOpen = true;
    const panels = await readPanels(page);
    const missingTabs = MODULE_KEYS.filter((key) => !panels.tabs[key].exists || !panels.tabs[key].visible);
    assert(missingTabs.length === 0, `Missing visible tool tabs: ${missingTabs.map((k) => MODULE_KEYS.includes(k) ? `[data-s2="tab-${k}"]` : k).join(', ')}`, panels.tabs);
    for (const key of MODULE_KEYS) {
      const tab = panels.tabs[key];
      const expectedLabel = MODULES[key].label;
      assert(new RegExp(expectedLabel, 'i').test(tab.name), `Tab for ${key} should be labelled ${expectedLabel}, got "${tab.name}"`, tab);
      assert(tab.tag === 'button' || tab.tag === 'a' || tab.tabIndex >= 0, `Tab ${key} is not keyboard-focusable: ${JSON.stringify(tab)}`);
    }
    assert(['button', 'a', 'summary'].includes(opened.state.controlTag) || opened.state.controlTag === 'div', `Disclosure control is not an interactive element: ${opened.state.controlTag}`);
    const hooksNow = await page.evaluate((hooks) => {
      const out = {};
      for (const hook of hooks) out[hook] = Boolean(document.querySelector(`[data-s2="${hook}"]`));
      return out;
    }, S2_REQUIRED_HOOKS);
    const spyNow = await readSpy(page);
    const exportsNow = {};
    for (const key of MODULE_KEYS) {
      const mod = spyNow && spyNow.modules ? spyNow.modules[key] : null;
      exportsNow[key] = mod && mod.exports ? { present: true, keys: mod.exports.keys, mountType: mod.exports.mountType } : { present: false };
    }
    const hooksForState = { ...hooksNow, coach: true, challenge: true, compare: true, recap: true };
    state.missing = missingContractReport({ assets: evidence.assets || {}, moduleExports: exportsNow, hooks: hooksForState });
    state.hooksPresence = hooksNow;
    evidence.toolsOpen = { control: opened.state, tabs: panels.tabs, visiblePanels: panels.visiblePanels, hooksNow };
    await recordShot(ctx, page, 's2-tools-open-1366.png');
    return { summary: 'Practice tools disclosure opens via its real control; four labelled tabs visible and focusable', tabs: Object.fromEntries(MODULE_KEYS.map((k) => [k, panels.tabs[k].name])) };
  });

  await run.check('s2.keyboard_tabs_and_focus', async () => {
    assert((await readToolsState(page)).expanded, 'Practice tools disclosure is not open before keyboard check');
    const results = [];
    for (const key of MODULE_KEYS) {
      const tabLoc = page.locator(`[data-s2="tab-${key}"]`).first();
      assert(await tabLoc.count() && await tabLoc.isVisible().catch(() => false), `Tab [data-s2="tab-${key}"] not visible`);
      // A real key press first: browsers show :focus-visible only after keyboard input.
      await page.keyboard.press('Tab');
      await tabLoc.focus();
      const focused = await readFocusInfo(page);
      assert(focused.exists && focused.visible && focused.connected, `Tab ${key} did not take keyboard focus`);
      const indicator = focused.outline || focused.shadow || focused.ancestorIndicator;
      assert(indicator, `Tab ${key} lacks a visible keyboard focus indicator: ${JSON.stringify(focused)}`);
      await page.keyboard.press('Enter');
      try {
        await waitUntil(async () => (await readPanels(page)).panels[key].visible, 2000, `panel-${key} visible via keyboard`, 50);
      } catch (_) {
        await page.keyboard.press('Space');
        await waitUntil(async () => (await readPanels(page)).panels[key].visible, 2000, `panel-${key} visible via Space`, 50);
      }
      const panels = await readPanels(page);
      assert(panels.panels[key].visible, `Keyboard activation did not show panel-${key}`, panels.panels);
      assert(panels.visiblePanels.length === 1 && panels.visiblePanels[0] === key, `Expected exactly one visible panel (${key}), got ${JSON.stringify(panels.visiblePanels)}`);
      state.mountsVisited.add(key);
      await sleep(90);
      results.push({ key, indicator, visiblePanels: panels.visiblePanels });
    }
    const speech = speechProblems((await readSpy(page)).speech, null);
    assert(speech.length === 0, `Tab switching triggered auto-speech: ${speech.join('; ')}`);
    evidence.keyboardTabs = results;
    return { summary: 'all four tabs activate with keyboard Enter/Space, one panel visible at a time, no auto-speech', tabs: results.map((r) => r.key) };
  });

  await run.check('s2.module_mount_lifecycle', async () => {
    assert(state.missing.ok, `Cannot verify module mounts because interface is incomplete: ${JSON.stringify(state.missing)}`, state.missing);
    const spy = await readSpy(page);
    const panels = await readPanels(page);
    const issues = [];
    for (const key of MODULE_KEYS) {
      const mod = spy.modules[key];
      const rec = mod.records[0];
      if (!rec) { issues.push(`${key}: never mounted after tab visit`); continue; }
      if (mod.records.length !== 1) issues.push(`${key}: mounted ${mod.records.length} times (must not remount on tab switches)`);
      if (!rec.rootConnectedAtMount) issues.push(`${key}: root was not attached at synchronous mount`);
      if (rec.mountError) issues.push(`${key}: mount threw ${rec.mountError}`);
      if (rec.returnedUpdate !== true || rec.returnedDestroy !== true) issues.push(`${key}: mount must return {update,destroy}, keys=${JSON.stringify(rec.mountReturnKeys)}`);
      if (!(rec.mountReturnKeys || []).includes('update') || !(rec.mountReturnKeys || []).includes('destroy')) issues.push(`${key}: returned object lacks update/destroy`);
      if (!(rec.updateCount >= 1) || !(rec.updates && rec.updates.length >= 1)) issues.push(`${key}: host did not immediately call update on mount`);
      if (rec.bridgeMethods.length !== 4) issues.push(`${key}: bridge methods ${JSON.stringify(rec.bridgeMethods)} != ${JSON.stringify(BRIDGE_METHODS)}`);
      if ((rec.bridgeKeys || []).slice().sort().join(',') !== BRIDGE_METHODS.slice().sort().join(',')) issues.push(`${key}: bridge keys ${JSON.stringify(rec.bridgeKeys)} != ${JSON.stringify(BRIDGE_METHODS)}`);
      if (!panels.roots[key].exists || !panels.roots[key].inPanel) issues.push(`${key}: [data-s2="${key}"] missing inside [data-s2="panel-${key}"]`);
      if (panels.roots[key].mountToken !== rec.token) issues.push(`${key}: current root token ${panels.roots[key].mountToken} != mount token ${rec.token} (remounted)`);
      const firstState = rec.updates[0];
      const stateProblems = stateSummaryProblems(firstState);
      for (const issue of stateProblems) issues.push(`${key} initial state: ${issue}`);
      if (firstState.active !== key) issues.push(`${key}: initial active state is ${JSON.stringify(firstState.active)}, expected ${key}`);
    }
    // Switch away from the last tab and verify hidden modules remain mounted and hidden.
    await activateTab(page, 'coach', 'click');
    const afterSwitch = await readSpy(page);
    const panelAfter = await readPanels(page);
    for (const key of MODULE_KEYS) {
      if (afterSwitch.modules[key].records.length !== 1) issues.push(`${key}: remounted after switching back`);
      if (key !== 'coach' && panelAfter.panels[key].visible) issues.push(`panel-${key} remained visible while coach active`);
      if (!afterSwitch.modules[key].lastRootConnected) issues.push(`${key}: root disconnected while hidden`);
    }
    const inUpdateBridge = Object.values(afterSwitch.modules).flatMap((m) => m.records.flatMap((r) => r.bridgeCalls)).filter((c) => c.duringUpdate);
    if (inUpdateBridge.length) issues.push(`module called bridge from update(): ${JSON.stringify(inUpdateBridge.slice(0, 2))}`);
    evidence.mountLifecycle = { mounts: Object.fromEntries(MODULE_KEYS.map((k) => [k, { records: spy.modules[k].records.length, updateCount: spy.modules[k].records[0]?.updateCount, returnedKeys: spy.modules[k].records[0]?.mountReturnKeys }])) };
    assert(issues.length === 0, `Module mount lifecycle violations: ${issues.slice(0, 8).join('; ')}`, { issues });
    return { summary: 'all four modules mount synchronously into attached roots on first visit, update immediately, keep bridge {setCircuit,setProbe,open,close}, do not remount', mounts: evidence.mountLifecycle.mounts };
  });

  await run.check('s2.module_interactions_all_four', async () => {
    assert(state.missing.ok, `Cannot interact with missing modules: ${JSON.stringify(state.missing)}`, state.missing);
    const pagesBefore = ctx.pageErrors.length;
    const measureBefore = ctx.measureLog.length;
    const results = [];
    const issues = [];
    for (const key of MODULE_KEYS) {
      await activateTab(page, key, 'click');
      const beforeSpy = await readSpy(page);
      const speechBeforeLen = beforeSpy.speech.length;
      const recBefore = beforeSpy.modules[key].records[beforeSpy.modules[key].records.length - 1];
      const bridgeBefore = recBefore ? recBefore.bridgeCalls.length : 0;
      const updateBefore = recBefore ? recBefore.updateCount : 0;
      const outcome = await interactWithModule(page, ctx, key);
      const afterSpy = await readSpy(page);
      const recAfter = afterSpy.modules[key].records[afterSpy.modules[key].records.length - 1];
      const newBridgeCalls = recAfter ? recAfter.bridgeCalls.slice(bridgeBefore) : [];
      for (const call of newBridgeCalls) {
        for (const problem of validateBridgeCallRecord(call, key)) issues.push(`${key}: ${problem}`);
      }
      if (!outcome.totalInteractions) issues.push(`${key}: no interactive controls could be driven (${outcome.controls} controls)`);
      const rootStillVisible = await page.locator(`[data-s2="${key}"]`).first().count() > 0
        && await page.evaluate((k) => Boolean(document.querySelector(`[data-s2="${k}"]`)), key);
      if (!rootStillVisible) issues.push(`${key}: module root disappeared after interaction`);
      if (outcome.totalInteractions > 0 && recAfter && recAfter.updateCount < updateBefore) issues.push(`${key}: update count went backwards`);
      const newSpeech = afterSpy.speech.slice(speechBeforeLen);
      for (const entry of newSpeech) {
        if (entry.kind === 'speak' && (entry.active !== key || entry.interaction !== key)) {
          issues.push(`${key}: speech outside active user-initiated ${key} (active=${entry.active}, interaction=${entry.interaction})`);
        }
      }
      const history = await readWorkspaceState(page);
      const probe = await page.evaluate(() => ['in', 'out'].map((name) => {
        const el = document.querySelector(`[data-probe="${name}"]`);
        return { name, pressed: el ? el.getAttribute('aria-pressed') : null };
      }));
      results.push({ key, outcome: { controls: outcome.controls, clicked: outcome.clicked, typed: outcome.typed, selected: outcome.selected, interactions: outcome.interactions }, newBridgeCalls: newBridgeCalls.length, updateCount: recAfter ? recAfter.updateCount : 0, rootStillVisible, probe });
      state.interactions[key] = { outcome, newBridgeCalls };
      await recordShot(ctx, page, `s2-module-${key}-1366.png`);
    }
    const measureAfter = ctx.measureLog.length;
    if (measureAfter !== measureBefore) issues.push(`module interactions issued ${measureAfter - measureBefore} /measure/ request(s) (modules must not save)`);
    if (ctx.pageErrors.length !== pagesBefore) issues.push(`page error during module interactions: ${JSON.stringify(ctx.pageErrors.slice(pagesBefore))}`);
    state.designS2 = await page.evaluate(() => {
      const roots = [...document.querySelectorAll('[data-s2]')];
      const styles = [];
      let text = '';
      for (const root of roots) {
        const r = root.getBoundingClientRect();
        const cs = getComputedStyle(root);
        const visible = r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !root.closest('[hidden]');
        if (!visible) continue;
        text += ` ${root.innerText || ''}`;
        for (const el of [root, ...root.querySelectorAll('*')].slice(0, 250)) {
          const style = getComputedStyle(el);
          if (style.backgroundImage && style.backgroundImage !== 'none') styles.push(style.backgroundImage);
        }
      }
      return { visibleS2Count: roots.filter((el) => {
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.closest('[hidden]');
      }).length, styles, text: text.slice(0, 4000), opens: window.__s2Spy ? window.__s2Spy.opens : 0 };
    });
    evidence.moduleInteractions = results;
    assert(issues.length === 0, `Module interaction violations: ${issues.slice(0, 8).join('; ')}`, { issues, results });
    return { summary: `real controls driven in all four modules (${results.map((r) => `${r.key}:${r.outcome.clicked + r.outcome.typed + r.outcome.selected}`).join(', ')}); no measure writes; no page errors`, results };
  });

  await run.check('s2.bridge_contract_and_state_broadcast', async () => {
    assert(state.missing.ok, `Cannot verify S2 state contract with missing modules/tools: ${JSON.stringify(state.missing)}`, state.missing);
    const issues = [];
    const spy0 = await readSpy(page);
    for (const key of MODULE_KEYS) {
      const recs = spy0.modules[key].records;
      if (!recs.length) { issues.push(`${key}: not mounted`); continue; }
      for (const rec of recs) {
        if (rec.bridgeKeys.slice().sort().join(',') !== BRIDGE_METHODS.slice().sort().join(',')) issues.push(`${key}: bridge keys mismatch`);
        for (const call of rec.bridgeCalls) {
          for (const problem of validateBridgeCallRecord(call, key)) issues.push(`${key}: ${problem}`);
        }
      }
    }
    // Reset to nominal first through the real S1 control.
    const beforeReset = await readModuleSnapshots(page);
    const resetStart = ctx.previewLog.length;
    await page.locator('[data-s1="reset"]').first().click();
    const resetEntry = await waitForPreviewEntry(ctx, resetStart, (body) => isClose(body.resistance_ohm, 1000, 0, 1e-6) && isClose(body.frequency_hz, 1000, 0, 1e-6) && (body.reading_vpp ?? null) === null, 8000, 'reset nominal preview');
    await validatePreviewEntry(ctx, tools, resetEntry, 'S2 reset nominal preview', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: null });
    await waitUntil(async () => {
      const snap = await readModuleSnapshots(page);
      return MODULE_KEYS.every((key) => {
        const latest = snap.modules[key].latest;
        return latest && latest.status === 'ready' && latest.snapshot && latest.snapshot.r === 1000 && latest.snapshot.f === 1000 && latest.probe === 'out';
      });
    }, 4000, 'all modules receive reset ready state', 60).catch(() => {});
    const afterReset = await readModuleSnapshots(page);
    const resetIdBeforeF = afterReset.modules.coach.latest ? afterReset.modules.coach.latest.resetId : null;
    const revisionBeforeF = afterReset.modules.coach.latest ? afterReset.modules.coach.latest.revision : null;
    for (const key of MODULE_KEYS) {
      const latest = afterReset.modules[key].latest;
      if (!latest) { issues.push(`${key}: no reset state broadcast`); continue; }
      if (latest.r !== 1000 || latest.f !== 1000 || latest.probe !== 'out') issues.push(`${key}: reset state wrong ${latest.r}/${latest.f}/${latest.probe}`);
      if (!(latest.revision > (beforeReset.modules[key].latest ? beforeReset.modules[key].latest.revision : -1))) issues.push(`${key}: revision did not increase on reset broadcast`);
    }
    // Active module currently coach; change frequency with network latency to observe stale snapshot null and broadcasts to hidden modules.
    await activateTab(page, 'coach', 'click');
    const cdp = await ctx.context.newCDPSession(page);
    await cdp.send('Network.enable');
    let fEntry = null;
    try {
      await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 320, downloadThroughput: -1, uploadThroughput: -1, connectionType: 'wifi' });
      const hz = page.locator('[data-s1="hz"]').first();
      const start = ctx.previewLog.length;
      await hz.click();
      await hz.fill('100');
      await hz.press('Enter');
      await sleep(70);
      await waitUntil(async () => {
        const snap = await readModuleSnapshots(page);
        return MODULE_KEYS.every((key) => {
          const latest = snap.modules[key].latest;
          return latest && latest.r === 1000 && latest.f === 100 && latest.snapshot === null;
        });
      }, 1500, 'stale nullable state broadcast', 30).catch(() => {});
      const during = await readModuleSnapshots(page);
      for (const key of MODULE_KEYS) {
        const latest = during.modules[key].latest;
        if (!latest) { issues.push(`${key}: no loading state broadcast while preview pending`); continue; }
        if (latest.r !== 1000 || latest.f !== 100) issues.push(`${key}: pending state r/f ${latest.r}/${latest.f} != 1000/100`);
        if (latest.snapshot !== null) issues.push(`${key}: stale snapshot was not null while preview pending`);
        if (latest.active !== 'coach') issues.push(`${key}: state.active ${latest.active} != coach`);
        if (latest.resetId !== resetIdBeforeF) issues.push(`${key}: resetId changed on frequency change`);
        if (!(latest.revision > revisionBeforeF)) issues.push(`${key}: revision did not increase for pending broadcast`);
      }
      fEntry = await waitForPreviewEntry(ctx, start, (body) => isClose(body.resistance_ohm, 1000, 0, 1e-6) && isClose(body.frequency_hz, 100, 0, 1e-6) && (body.reading_vpp ?? null) === null, 9000, 'delayed 100 Hz preview');
      await fEntry.promise;
    } finally {
      await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1, connectionType: 'none' }).catch(() => {});
    }
    await validatePreviewEntry(ctx, tools, fEntry, 'S2 100 Hz delayed preview', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: null });
    await waitUntil(async () => {
      const snap = await readModuleSnapshots(page);
      return MODULE_KEYS.every((key) => {
        const latest = snap.modules[key].latest;
        return latest && latest.snapshot && latest.snapshot.f === 100 && latest.snapshot.r === 1000 && latest.status === 'ready' && latest.snapshot.output_vpp === fEntry.responseJson.output_vpp;
      });
    }, 4000, 'all modules receive 100 Hz ready snapshot', 60).catch(() => {});
    const afterF = await readModuleSnapshots(page);
    for (const key of MODULE_KEYS) {
      const latest = afterF.modules[key].latest;
      if (!latest || !latest.snapshot) { issues.push(`${key}: no ready snapshot after 100 Hz broadcast`); continue; }
      if (latest.snapshot.output_vpp !== fEntry.responseJson.output_vpp) issues.push(`${key}: snapshot output_vpp ${latest.snapshot.output_vpp} != real HTTP ${fEntry.responseJson.output_vpp}`);
      if (latest.snapshot.driveLen < 128 || latest.snapshot.waveLen < 128) issues.push(`${key}: snapshot arrays shorter than 128`);
      if (latest.resetId !== resetIdBeforeF) issues.push(`${key}: resetId changed on frequency preview`);
      if (latest.active !== 'coach') issues.push(`${key}: active ${latest.active} != coach`);
    }
    // Probe switching: only probe changes, no extra preview request, no auto-fill/check/save.
    const previewCountBeforeProbe = ctx.previewLog.length;
    const readingBeforeProbe = (await readWorkspaceState(page)).reading;
    await page.locator('[data-probe="in"]').first().click();
    await waitUntil(async () => {
      const snap = await readModuleSnapshots(page);
      return MODULE_KEYS.every((key) => snap.modules[key].latest && snap.modules[key].latest.probe === 'in');
    }, 3000, 'all modules receive probe=in', 50).catch(() => {});
    const afterProbe = await readModuleSnapshots(page);
    for (const key of MODULE_KEYS) {
      const latest = afterProbe.modules[key].latest;
      if (!latest || latest.probe !== 'in') issues.push(`${key}: probe in not broadcast`);
      if (!latest || latest.r !== 1000 || latest.f !== 100) issues.push(`${key}: probe switch changed r/f`);
    }
    await sleep(200);
    if (ctx.previewLog.length !== previewCountBeforeProbe) issues.push(`probe switch issued ${ctx.previewLog.length - previewCountBeforeProbe} extra preview request(s)`);
    const wsAfterProbe = await readWorkspaceState(page);
    if (wsAfterProbe.reading !== '' || readingBeforeProbe !== '') issues.push('probe switch auto-filled/changed reading input');
    if (wsAfterProbe.saveVisible) issues.push('probe switch exposed a save action');
    // Reset circuit: resetId increases only on Reset circuit and modules get nominal state.
    const resetStart2 = ctx.previewLog.length;
    await page.locator('[data-s1="reset"]').first().click();
    const resetEntry2 = await waitForPreviewEntry(ctx, resetStart2, (body) => isClose(body.resistance_ohm, 1000, 0, 1e-6) && isClose(body.frequency_hz, 1000, 0, 1e-6) && (body.reading_vpp ?? null) === null, 8000, 'second reset preview');
    await resetEntry2.promise;
    await waitUntil(async () => {
      const snap = await readModuleSnapshots(page);
      return MODULE_KEYS.every((key) => { const latest = snap.modules[key].latest; return latest && latest.r === 1000 && latest.f === 1000 && latest.probe === 'out' && latest.snapshot; });
    }, 4000, 'all modules receive second reset nominal', 60).catch(() => {});
    const afterReset2 = await readModuleSnapshots(page);
    for (const key of MODULE_KEYS) {
      const latest = afterReset2.modules[key].latest;
      if (!latest) { issues.push(`${key}: no state after reset`); continue; }
      if (latest.resetId !== resetIdBeforeF + 1) issues.push(`${key}: resetId ${latest.resetId} != ${resetIdBeforeF + 1} on Reset circuit`);
      if (latest.probe !== 'out') issues.push(`${key}: reset did not restore probe out`);
    }
    // Identical ready setting must not issue another preview request.
    const previewCountBeforeSame = ctx.previewLog.length;
    const rInput = page.locator('[data-s1="r"]').first();
    await rInput.click();
    await rInput.press('Enter');
    await sleep(320);
    if (ctx.previewLog.length !== previewCountBeforeSame) issues.push(`identical ready setting issued ${ctx.previewLog.length - previewCountBeforeSame} extra preview request(s)`);
    if (ctx.measureLog.length !== 0) issues.push(`${ctx.measureLog.length} measure write(s) during state contract checks`);
    // Validate every recorded state summary across all modules.
    const finalSpy = await readSpy(page);
    for (const key of MODULE_KEYS) {
      const rec = finalSpy.modules[key].records[finalSpy.modules[key].records.length - 1];
      if (!rec) continue;
      let prevRev = -Infinity;
      let prevReset = -Infinity;
      for (let i = 0; i < rec.updates.length; i += 1) {
        const update = rec.updates[i];
        for (const problem of stateSummaryProblems(update)) issues.push(`${key} update[${i}]: ${problem}`);
        if (!(update.revision > prevRev)) issues.push(`${key} update[${i}]: revision ${update.revision} did not increase from ${prevRev}`);
        prevRev = update.revision;
        if (update.resetId < prevReset) issues.push(`${key} update[${i}]: resetId decreased from ${prevReset} to ${update.resetId}`);
        prevReset = update.resetId;
        for (const call of rec.bridgeCalls) {
          if (call.duringUpdate) issues.push(`${key}: bridge.${call.method} called from update()`);
        }
      }
    }
    evidence.stateBroadcast = {
      resetIdBefore: resetIdBeforeF,
      resetIdAfter: afterReset2.modules.coach.latest?.resetId,
      delayed: { requestF: fEntry.requestJson.frequency_hz, output_vpp: fEntry.responseJson.output_vpp, previewMs: fEntry.totalMs },
      updateCounts: Object.fromEntries(MODULE_KEYS.map((k) => [k, finalSpy.modules[k].records[0]?.updateCount || 0])),
      bridgeCallCounts: Object.fromEntries(MODULE_KEYS.map((k) => [k, finalSpy.modules[k].records.flatMap((r) => r.bridgeCalls).length])),
    };
    assert(issues.length === 0, `S2 state/bridge contract violations: ${issues.slice(0, 8).join('; ')}`, { issues });
    return { summary: 'bridge calls are synchronous booleans; all four modules (including hidden ones) receive every broadcast; snapshot null while stale/current when ready; resetId changes only on Reset; identical setting sends no request', resetId: evidence.stateBroadcast.resetIdAfter };
  });

  await run.check('s2.real_sample_changes_and_history', async () => {
    // Works on both isolated and merged branches: proves the real RC workspace
    // still produces real samples/history and never saves without an explicit click.
    const nominalResetStart = ctx.previewLog.length;
    await page.locator('[data-s1="reset"]').first().click();
    const nominalEntry = await waitForPreviewEntry(ctx, nominalResetStart, (body) => isClose(body.resistance_ohm, 1000, 0, 1e-6) && isClose(body.frequency_hz, 1000, 0, 1e-6) && (body.reading_vpp ?? null) === null, 8000, 'real samples nominal reset');
    await nominalEntry.promise;
    await sleep(120);
    const nominal = nominalEntry.responseJson || state.baselinePreview || {};
    const start100 = ctx.previewLog.length;
    const hz = page.locator('[data-s1="hz"]').first();
    await hz.click();
    await hz.fill('100');
    await hz.press('Enter');
    const entry100 = await waitForPreviewEntry(ctx, start100, (body) => isClose(body.resistance_ohm, 1000, 0, 1e-6) && isClose(body.frequency_hz, 100, 0, 1e-6) && (body.reading_vpp ?? null) === null, 8000, '100 Hz real sample preview');
    await validatePreviewEntry(ctx, tools, entry100, 'real sample change 100 Hz', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: null });
    const changed = entry100.responseJson;
    assert(isFiniteNumber(changed.output_vpp) && Math.abs(changed.output_vpp - nominal.output_vpp) > 0.2, `Changing frequency did not change real sample amplitude (${changed.output_vpp} vs ${nominal.output_vpp})`);
    const diffHead = JSON.stringify(changed.wave[0]) !== JSON.stringify(nominal.wave[0]) || JSON.stringify(changed.drive[20]) !== JSON.stringify(nominal.drive[20]);
    assert(diffHead, 'Changing frequency did not change the real drive/wave samples');
    assert(changed.wave.length >= 128 && changed.drive.length >= 128, 'Real sample arrays shorter than 128');
    // Real checks produce session history newest-first and no unintended save.
    const check1 = await checkReading(page, ctx, 2.0, 1000, 100, 'enter');
    await validatePreviewEntry(ctx, tools, check1, '100 Hz 2.00 check', { resistance_ohm: 1000, frequency_hz: 100, reading_vpp: 2.0 });
    const verdict1 = check1.responseJson.verdict;
    assert(verdict1 === 'inconclusive', `100 Hz 2.00 Vpp expected inconclusive, got ${verdict1}`);
    const ws1 = await readWorkspaceState(page);
    assert(ws1.historyCount === 1, `Expected one history row after first check, got ${ws1.historyCount}`);
    assert(ws1.verdict === 'inconclusive', `Expected DOM result verdict inconclusive, got ${ws1.verdict}`);
    const measureBefore = ctx.measureLog.length;
    const dbBefore = dbSnapshot(ctx, tools, 'student', ctx.rcId);
    assert(measureBefore === 0, `Unintended /measure/ request after checks: ${measureBefore}`);
    assert(dbBefore.measurement_count === 0, `Unintended database measurement after checks: ${dbBefore.measurement_count}`);
    // Reset and run nominal consistent check; history becomes newest-first with two entries.
    const resetForCheckStart = ctx.previewLog.length;
    await page.locator('[data-s1="reset"]').first().click();
    const resetForCheck = await waitForPreviewEntry(ctx, resetForCheckStart, (body) => isClose(body.resistance_ohm, 1000, 0, 1e-6) && isClose(body.frequency_hz, 1000, 0, 1e-6) && (body.reading_vpp ?? null) === null, 8000, 'reset before nominal check');
    await resetForCheck.promise;
    await sleep(100);
    const check2 = await checkReading(page, ctx, 1.69, 1000, 1000, 'enter');
    await validatePreviewEntry(ctx, tools, check2, 'nominal 1.69 check', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 1.69 });
    assert(check2.responseJson.verdict === 'consistent', `Nominal 1.69 expected consistent, got ${check2.responseJson.verdict}`);
    const ws2 = await readWorkspaceState(page);
    assert(ws2.historyCount === 2, `Expected two history rows after second check, got ${ws2.historyCount}`);
    assert(ws2.verdict === 'consistent', `Expected DOM consistent verdict, got ${ws2.verdict}`);
    assert(/consistent|agreement|inside/i.test(ws2.resultText), `Consistent feedback copy missing: ${ws2.resultText}`);
    assert(ws2.saveVisible, 'Consistent nominal result did not expose enabled Save reading action');
    assert(ws2.reading === '1.69', `Reading input lost checked value: ${ws2.reading}`);
    if (state.missing && state.missing.ok) {
      const spy = await readModuleSnapshots(page);
      for (const key of MODULE_KEYS) {
        const rec = spy.modules[key].record;
        if (!rec || !rec.updates.length) continue;
        const latest = rec.updates[rec.updates.length - 1];
        if (!latest.history || latest.history.length !== 2) {
          // Some module updates may occur before the DOM result; wait briefly for the broadcast.
          await sleep(120);
        }
      }
      await waitUntil(async () => {
        const snap = await readModuleSnapshots(page);
        return MODULE_KEYS.every((key) => snap.modules[key].latest && Array.isArray(snap.modules[key].latest.history) && snap.modules[key].latest.history.length === 2);
      }, 2500, 'history broadcast to all modules', 50).catch(() => {});
      const snap = await readModuleSnapshots(page);
      for (const key of MODULE_KEYS) {
        const history = snap.modules[key].latest ? snap.modules[key].latest.history : null;
        assert(Array.isArray(history) && history.length === 2, `${key}: history not broadcast with 2 entries (${JSON.stringify(history)})`);
        for (const issue of validateHistoryList(history)) assert(false, `${key}: history contract violation: ${issue}`);
        assert(history[0].verdict === 'consistent', `${key}: newest history entry should be consistent, got ${history[0].verdict}`);
        assert(history[1].verdict === 'inconclusive', `${key}: older history entry should be inconclusive, got ${history[1].verdict}`);
        assert(history[0].nominal === true && history[1].nominal === false, `${key}: nominal flags wrong: ${JSON.stringify(history.map((e) => e.nominal))}`);
        assert(history[0].reading === 1.69 && Math.abs(history[1].reading - 2) < 0.02, `${key}: history readings wrong`);
        assert(history[1].suggested === 1000, `${key}: inconclusive history suggested should be 1000, got ${history[1].suggested}`);
        assert(history[0].saved === false && history[1].saved === false, `${key}: checks must not be saved automatically`);
      }
    }
    assert(ctx.measureLog.length === 0, `Checks wrote ${ctx.measureLog.length} /measure/ request(s) before explicit save`);
    await recordShot(ctx, page, 's2-history-desktop-1366.png');
    evidence.realSamplesHistory = { nominalOutput: nominal.output_vpp, changedOutput: changed.output_vpp, sampleDiff: true, verdicts: [verdict1, check2.responseJson.verdict], modulesVerified: Boolean(state.missing && state.missing.ok), noWrites: ctx.measureLog.length === 0 };
    return { summary: `real preview samples changed (${nominal.output_vpp.toFixed(3)} -> ${changed.output_vpp.toFixed(3)} Vpp); two real checks built newest-first history; zero unintended saves`, changedOutput: changed.output_vpp };
  });

  await run.check('s2.explicit_save_updates_history', async () => {
    const ws = await readWorkspaceState(page);
    if (!ws.saveVisible) {
      // Recreate the nominal consistent state if a previous check left another state.
      const resetStart = ctx.previewLog.length;
      await page.locator('[data-s1="reset"]').first().click();
      const resetEntry = await waitForPreviewEntry(ctx, resetStart, (body) => isClose(body.resistance_ohm, 1000, 0, 1e-6) && isClose(body.frequency_hz, 1000, 0, 1e-6) && (body.reading_vpp ?? null) === null, 8000, 'reset before explicit save');
      await resetEntry.promise;
      await sleep(100);
      const check = await checkReading(page, ctx, 1.69, 1000, 1000, 'enter');
      await validatePreviewEntry(ctx, tools, check, 'pre-save consistent check', { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: 1.69 });
    }
    const before = await readWorkspaceState(page);
    assert(before.saveVisible, `Save reading action not visible/enabled for nominal consistent state: ${JSON.stringify(before)}`);
    const measureStart = ctx.measureLog.length;
    const saveLoc = page.locator('[data-s1="save"]').first();
    const responsePromise = page.waitForResponse((response) => {
      try { return new RegExp(`^/api/labs/${ctx.rcId}/measure/$`).test(new URL(response.url()).pathname) && response.request().method() === 'POST'; } catch (_) { return false; }
    }, { timeout: 12000 });
    const [response] = await Promise.all([responsePromise, saveLoc.click()]);
    const measureEntry = await waitUntil(() => ctx.measureLog.slice(measureStart).find((item) => item.done), 5000, 'measure response logged', 40);
    await measureEntry.promise;
    assert(response.status() === 200 && measureEntry.status === 200, `Explicit save returned HTTP ${measureEntry.status}`);
    assert(ctx.measureLog.length - measureStart === 1, `Explicit save issued ${ctx.measureLog.length - measureStart} measure requests, expected 1`);
    const body = measureEntry.requestJson;
    assert(body && Object.keys(body).sort().join(',') === 'idx,value', `Measure body keys must be {idx,value}, got ${JSON.stringify(body)}`);
    assert(Number(body.idx) === ctx.vppIdx, `Measure idx ${body.idx} != vpp idx ${ctx.vppIdx}`);
    assert(Math.abs(Number(body.value) - 1.69) <= 0.005, `Measure value ${body.value} is not the checked reading 1.69`);
    assert(measureEntry.responseJson && measureEntry.responseJson.status === 'inside', `Measure response status ${measureEntry.responseJson && measureEntry.responseJson.status} != inside`);
    await sleep(320);
    const after = await readWorkspaceState(page);
    assert(/saved/i.test(after.resultText) || after.historyRows.some((row) => /saved/i.test(row)), `UI does not reflect saved history after explicit save: ${JSON.stringify(after)}`);
    const db = dbSnapshot(ctx, tools, 'student', ctx.rcId);
    assert(db.measurement_count === 1, `Expected exactly one DB measurement after explicit save, got ${db.measurement_count}`, db);
    assert(db.measurements[0].idx === ctx.vppIdx && Math.abs(db.measurements[0].value - 1.69) <= 0.005 && db.measurements[0].status === 'inside', `Stored measurement wrong: ${JSON.stringify(db.measurements[0])}`);
    ctx.savedCount = 1;
    state.explicitSaved = true;
    if (state.missing && state.missing.ok) {
      await waitUntil(async () => {
        const snap = await readModuleSnapshots(page);
        return MODULE_KEYS.every((key) => snap.modules[key].latest && Array.isArray(snap.modules[key].latest.history) && snap.modules[key].latest.history.length >= 2 && snap.modules[key].latest.history.some((entry) => entry.saved === true));
      }, 2500, 'saved history broadcast to all modules', 50).catch(() => {});
      const snap = await readModuleSnapshots(page);
      for (const key of MODULE_KEYS) {
        const history = snap.modules[key].latest ? snap.modules[key].latest.history : null;
        assert(Array.isArray(history), `${key}: no history after save`);
        const saved = history.filter((entry) => entry.saved === true);
        assert(saved.length === 1, `${key}: expected exactly one saved entry (save updates same id), got ${saved.length}`);
        const consistent = history.filter((entry) => entry.verdict === 'consistent');
        assert(consistent.length === 1, `${key}: saved check duplicated (${consistent.length} consistent entries)`);
        assert(consistent[0].saved === true && consistent[0].id === saved[0].id, `${key}: save did not update the same check id`);
      }
    }
    await recordShot(ctx, page, 's2-saved-history-1366.png');
    evidence.explicitSave = { request: body, status: measureEntry.responseJson.status, dbCount: db.measurement_count, modulesVerified: Boolean(state.missing && state.missing.ok) };
    return { summary: `explicit Save reading sent one POST /measure/ {idx:${body.idx},value:${body.value}}; history updated same id; DB count 1`, idx: body.idx };
  });

  await run.check('s2.responsive_overflow', async () => {
    const viewports = [
      { width: 360, height: 740, name: '360x740' },
      { width: 390, height: 844, name: '390x844' },
      { width: 768, height: 1024, name: '768x1024' },
      { width: 1366, height: 768, name: '1366x768' },
      { width: 1920, height: 1080, name: '1920x1080' },
    ];
    const results = [];
    const problems = [];
    for (const vp of viewports) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await sleep(180);
      if (await pageVisible(page, '[data-s1="workspace"]')) {
        // Keep workspace/tools view for overflow checks; do not navigate away.
      } else {
        await ensureHome(page, ctx);
        await openWorkspace(page, ctx, `responsive ${vp.name}`);
      }
      if (await pageVisible(page, '[data-s2="tools"]')) {
        const info = await readToolsState(page);
        if (!info.expanded) await setToolsOpen(page, true).catch(() => {});
      }
      await sleep(120);
      const report = await overflowReport(page);
      results.push({ viewport: vp.name, scrollWidth: report.scrollWidth, innerWidth: report.innerWidth, overflow: report.horizontalOverflow, offenders: report.offenders.slice(0, 3) });
      if (report.horizontalOverflow || report.offenders.length) problems.push(`${vp.name}: overflow ${report.scrollWidth}>${vp.width} offenders=${JSON.stringify(report.offenders.slice(0, 2))}`);
      if (vp.width === 390) await recordShot(ctx, page, 's2-workspace-mobile-390.png');
    }
    await page.setViewportSize({ width: 1366, height: 768 });
    await sleep(180);
    evidence.responsive = results;
    assert(problems.length === 0, `Horizontal overflow detected: ${problems.slice(0, 4).join('; ')}`, { problems, results });
    return { summary: 'no horizontal overflow at 360/390/768/1366/1920 CSS px in workspace/tools view', results: results.map((r) => ({ viewport: r.viewport, overflow: r.overflow })) };
  });

  await run.check('s2.mobile_tools_repeat', async () => {
    assert(state.missing.ok, `Cannot repeat tools/module flow at mobile because S2 interface is incomplete: ${JSON.stringify(state.missing)}`, state.missing);
    await page.setViewportSize({ width: 390, height: 844 });
    await sleep(200);
    // Close and re-open the disclosure with a real CDP touch tap, then touch a tab.
    const closed = await setToolsOpen(page, false);
    assert(closed.ok, `Could not close Practice tools before mobile touch repeat: ${closed.reason || JSON.stringify(closed.state)}`);
    const cdp = await ctx.context.newCDPSession(page);
    await cdp.send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 1 });
    let mobilePanels = null;
    try {
      await readToolsState(page);
      await touchTap(page, ctx, '[data-s2-qa-toggle="1"]');
      await waitUntil(async () => (await readToolsState(page)).expanded, 2500, 'mobile touch opens Practice tools', 60);
      const panelsBefore = await readPanels(page);
      const tabKey = 'challenge';
      assert(panelsBefore.tabs[tabKey].visible, `Mobile tab ${tabKey} not visible after touch open`);
      await touchTap(page, ctx, `[data-s2="tab-${tabKey}"]`);
      await waitUntil(async () => (await readPanels(page)).panels[tabKey].visible, 2500, 'mobile touch selects Predict tab', 60);
      await page.evaluate((k) => { if (window.__s2Spy) window.__s2Spy.lastInteractionModule = k; }, tabKey);
      const outcome = await interactWithModule(page, ctx, tabKey);
      await page.evaluate(() => { if (window.__s2Spy) window.__s2Spy.lastInteractionModule = null; });
      assert(outcome.totalInteractions >= 1, `Mobile touch repeat could not interact with ${tabKey} module controls: ${JSON.stringify(outcome)}`, outcome);
      mobilePanels = await readPanels(page);
      assert(mobilePanels.visiblePanels.length === 1 && mobilePanels.visiblePanels[0] === tabKey, `Mobile view must show exactly one panel, got ${JSON.stringify(mobilePanels.visiblePanels)}`);
      const overflow = await overflowReport(page);
      assert(!overflow.horizontalOverflow && overflow.offenders.length === 0, `Mobile tools/module overflow at 390: ${JSON.stringify(overflow)}`, overflow);
      const targets = await inspectTargets(page, ['[data-s2="tools"]', `[data-s2="panel-${tabKey}"]`, '[data-s2="tab-coach"]', '[data-s2="tab-challenge"]', '[data-s2="tab-compare"]', '[data-s2="tab-recap"]']);
      const violations = targets.filter((item) => item.width < 43.5 || item.height < 43.5);
      assert(violations.length === 0, `Mobile tools/module touch targets below 44x44px: ${violations.slice(0, 6).map((v) => `${v.tag}[${v.s2 || v.s1}] "${v.name.slice(0, 24)}" ${v.width}x${v.height}`).join('; ')}`, { targets, violations });
      const spy = await readSpy(page);
      for (const key of MODULE_KEYS) {
        const mod = spy.modules[key];
        if (!mod.records.length) continue;
        if (mod.records.length !== 1) assert(false, `${key}: remounted during mobile repeat (${mod.records.length} mounts)`);
      }
      await recordShot(ctx, page, 's2-mobile-tools-390.png');
    } finally {
      await cdp.send('Emulation.setTouchEmulationEnabled', { enabled: false }).catch(() => {});
    }
    // Repeat the tools open/tab switch once more at desktop after mobile, proving both viewports work.
    await page.setViewportSize({ width: 1366, height: 768 });
    await sleep(220);
    await activateTab(page, 'compare', 'keyboard');
    await activateTab(page, 'recap', 'click');
    const desktopPanels = await readPanels(page);
    assert(desktopPanels.panels.recap.visible && desktopPanels.visiblePanels.length === 1, `Desktop repeat after mobile failed to show recap panel: ${JSON.stringify(desktopPanels.visiblePanels)}`);
    await recordShot(ctx, page, 's2-tools-desktop-repeat-1366.png');
    evidence.mobileRepeat = { mobilePanel: mobilePanels ? mobilePanels.visiblePanels : [], desktopPanel: desktopPanels.visiblePanels };
    return { summary: 'mobile 390 touch opens Practice tools, selects Predict, drives a real control with >=44px targets and no overflow; desktop repeat switches tabs without remount' };
  });

  await run.check('s2.destroy_on_exit_and_logout', async () => {
    // First exit via home-link while tools are open/mounted.
    if (await pageVisible(page, '[data-s1="workspace"]')) {
      if (!(await pageVisible(page, '[data-s2="tools"]'))) {
        // tools may be collapsed after mobile; still exit workspace.
      }
      const spyBeforeExit = await readSpy(page);
      const mounted = MODULE_KEYS.filter((key) => spyBeforeExit && spyBeforeExit.modules[key] && spyBeforeExit.modules[key].records.length > 0);
      await page.locator('[data-s1="home-link"]').first().click();
      await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 10000 });
      await sleep(220);
      const spyAfterExit = await readSpy(page);
      const issues = [];
      for (const key of mounted) {
        const rec = spyAfterExit.modules[key].records[spyAfterExit.modules[key].records.length - 1];
        if (!rec || rec.destroyCalls < 1) issues.push(`${key}: destroy not called on exit (${rec ? rec.destroyCalls : 'missing'})`);
        if (rec && rec.updateAfterDestroy > 0) issues.push(`${key}: update called ${rec.updateAfterDestroy} time(s) after destroy`);
      }
      const leftovers = await page.evaluate(() => [...document.querySelectorAll('[data-s2="coach"], [data-s2="challenge"], [data-s2="compare"], [data-s2="recap"], [data-s2="tools"]')].filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      }).length);
      if (leftovers) issues.push(`${leftovers} S2 hook(s) still visible after exit to home`);
      if (issues.length) assert(false, `S2 cleanup on exit violated: ${issues.join('; ')}`, { issues });
    }
    // Reopen workspace, open tools/mount modules, then logout from the workspace (account/session cleanup).
    const reopen = await openWorkspace(page, ctx, 'reopen before logout');
    if (reopen.entry) await reopen.entry.promise;
    if (state.missing && state.missing.ok) {
      const opened = await setToolsOpen(page, true);
      assert(opened.ok, `Could not open Practice tools before logout: ${opened.reason || JSON.stringify(opened.state)}`);
      for (const key of MODULE_KEYS) await activateTab(page, key, 'click');
    }
    // Reset spy last interaction before logout.
    await page.evaluate(() => { if (window.__s2Spy) window.__s2Spy.lastInteractionModule = null; });
    const spyBeforeLogout = await readSpy(page);
    const signOut = page.locator('#header button').filter({ hasText: /Sign out/i }).first();
    assert(await signOut.count() && await signOut.isVisible().catch(() => false), 'Header Sign out control missing');
    await signOut.click();
    await page.waitForSelector('#signin', { state: 'visible', timeout: 10000 });
    await sleep(260);
    const spyAfterLogout = await readSpy(page);
    const logoutIssues = [];
    for (const key of MODULE_KEYS) {
      const modBefore = spyBeforeLogout && spyBeforeLogout.modules[key];
      const modAfter = spyAfterLogout && spyAfterLogout.modules[key];
      if (!modBefore || !modBefore.records.length) continue;
      const recBefore = modBefore.records[modBefore.records.length - 1];
      const recAfter = modAfter.records[modAfter.records.length - 1];
      const beforeDestroy = recBefore.destroyCalls || 0;
      if (!recAfter || recAfter.destroyCalls <= beforeDestroy) logoutIssues.push(`${key}: destroy calls after logout ${recAfter ? recAfter.destroyCalls : 'missing'}, expected > ${beforeDestroy}`);
      if (recAfter && recAfter.updateAfterDestroy > 0) logoutIssues.push(`${key}: update after destroy on logout`);
    }
    const after = await page.evaluate(() => ({
      signinVisible: Boolean(document.querySelector('#signin')),
      workspaceVisible: Boolean(document.querySelector('[data-s1="workspace"]')),
      s2Roots: document.querySelectorAll('[data-s2="coach"], [data-s2="challenge"], [data-s2="compare"], [data-s2="recap"], [data-s2="tools"]').length,
      accountCleared: !sessionStorage.getItem('account'),
    }));
    if (!after.signinVisible || after.workspaceVisible) logoutIssues.push(`logout did not return to sign-in cleanly: ${JSON.stringify(after)}`);
    if (after.s2Roots !== 0) logoutIssues.push(`${after.s2Roots} S2 root(s) left in DOM after logout`);
    if (!after.accountCleared) logoutIssues.push('sessionStorage account not cleared on logout');
    await recordShot(ctx, page, 's2-logged-out-1366.png');
    evidence.cleanup = { after, logoutIssues };
    assert(logoutIssues.length === 0, `S2 logout cleanup violated: ${logoutIssues.join('; ')}`, { issues: logoutIssues, after });
    return { summary: 'exiting workspace and signing out destroy mounted modules once, remove all S2 roots and clear the session without errors', after };
  });

  await run.check('s2.instructor_role_no_tools', async () => {
    const spyBaseline = await readSpy(page);
    const mountCountsBefore = Object.fromEntries(MODULE_KEYS.map((key) => [key, spyBaseline && spyBaseline.modules[key] ? spyBaseline.modules[key].records.length : 0]));
    const pw = await demoPasswordFromLogin(page);
    if (!ctx.secrets.includes(pw)) ctx.secrets.push(pw);
    const login = await signIn(page, ctx, 'instructor', pw);
    const apiLogin = await apiRequest(ctx, '', 'POST', '/api/login/', { username: 'instructor', password: pw });
    assert(apiLogin.status === 200 && apiLogin.json && apiLogin.json.token, `Instructor API login failed HTTP ${apiLogin.status}`);
    ctx.instructorToken = String(apiLogin.json.token);
    ctx.secrets.push(ctx.instructorToken);
    if (login.token) ctx.secrets.push(login.token);
    await page.waitForSelector('.experiment', { state: 'visible', timeout: 12000 });
    await sleep(200);
    const info = await page.evaluate(() => ({
      header: (document.getElementById('header')?.innerText || '').replace(/\s+/g, ' ').trim(),
      cards: document.querySelectorAll('.experiment').length,
      s1Home: Boolean(document.querySelector('[data-s1="home"]')),
      workspace: Boolean(document.querySelector('[data-s1="workspace"]')),
      tools: document.querySelectorAll('[data-s2="tools"]').length,
      modules: document.querySelectorAll('[data-s2="coach"], [data-s2="challenge"], [data-s2="compare"], [data-s2="recap"]').length,
    }));
    assert(/instructor/i.test(info.header), `Instructor header missing: ${info.header.slice(0, 120)}`);
    assert(info.cards >= 16, `Instructor workspace shows only ${info.cards} cards`);
    assert(!info.s1Home && !info.workspace, 'Instructor account was routed into the student showcase/workspace');
    assert(info.tools === 0 && info.modules === 0, `S2 tools/modules rendered in instructor workspace: ${JSON.stringify(info)}`);
    // Open the RC lab in the staff classic bench and confirm no student S2 tools mount.
    const opened = await page.evaluate((rcId) => {
      const buttons = [...document.querySelectorAll('.experiment button')];
      const target = buttons.find((button) => {
        const card = button.closest('.experiment');
        return card && ((button.getAttribute('onclick') || '').includes(`openLab(${rcId}`) || card.querySelector('[onclick*="openLab("]')?.getAttribute('onclick')?.includes(`openLab(${rcId}`));
      });
      if (!target) return false;
      target.click();
      return true;
    }, ctx.rcId);
    assert(opened, `Could not open RC lab ${ctx.rcId} from instructor workspace`);
    await page.waitForSelector('.tabs', { state: 'visible', timeout: 12000 });
    const staffTabs = await page.locator('.tabs button').allTextContents();
    assert(staffTabs.some((name) => /Class results/i.test(name)) && staffTabs.some((name) => /Review & edit/i.test(name)), `Staff bench missing original tabs: ${staffTabs.join(', ')}`);
    const staffS2 = await page.evaluate(() => ({
      tools: document.querySelectorAll('[data-s2="tools"]').length,
      modules: document.querySelectorAll('[data-s2="coach"], [data-s2="challenge"], [data-s2="compare"], [data-s2="recap"]').length,
      workspace: Boolean(document.querySelector('[data-s1="workspace"]')),
    }));
    assert(!staffS2.workspace && staffS2.tools === 0 && staffS2.modules === 0, `Staff bench unexpectedly mounted student S2 tools: ${JSON.stringify(staffS2)}`);
    const spy = await readSpy(page);
    const mountCountsAfter = Object.fromEntries(MODULE_KEYS.map((key) => [key, spy && spy.modules[key] ? spy.modules[key].records.length : 0]));
    const newMounts = MODULE_KEYS.filter((key) => mountCountsAfter[key] !== mountCountsBefore[key]);
    assert(newMounts.length === 0, `S2 modules mounted during instructor/staff flow: ${newMounts.join(', ')} (before=${JSON.stringify(mountCountsBefore)} after=${JSON.stringify(mountCountsAfter)})`);
    await recordShot(ctx, page, 's2-instructor-1366.png');
    const signOut = page.locator('#header button').filter({ hasText: /Sign out/i }).first();
    await signOut.click();
    await page.waitForSelector('#signin', { state: 'visible', timeout: 10000 });
    evidence.instructor = { info, staffTabs: staffTabs.length, staffS2, mountCountsBefore, mountCountsAfter, newMounts };
    return { summary: 'instructor keeps the original teaching workspace and staff bench; zero S2 tools/modules mount; sign out returns to login', staffTabs: staffTabs.length };
  });

  await run.check('s2.exam_disallowed_no_tools_or_leak', async () => {
    assert(ctx.instructorToken, 'Instructor token missing; cannot create isolated Exam fixture');
    const detail = ctx.rcDetail;
    const examTitle = `S2 Gate Exam ${Date.now()}`;
    const payload = {
      title: examTitle,
      summary: detail.summary,
      netlist: detail.netlist,
      config: { ...detail.config },
      readings: (detail.readings || []).map((item) => {
        const field = { metric: item.metric, label: item.label, tolerance: item.tolerance ?? 5 };
        if (item.absolute !== undefined) field.absolute = item.absolute;
        if (item.frequency !== undefined) field.frequency = item.frequency;
        if (item.setting !== undefined) field.setting = item.setting;
        return field;
      }),
      questions: [],
      mode: 'exam',
      policy: { ai_mode: 'hints_only', max_hints: 1, max_attempts: 2, hide_expected: true, allow_photo_metrics: false, allow_exploration: false, approved_hints: [] },
      published: true,
      confirmed: true,
      source: detail.source || 'S2 isolated exam gate fixture created through the real instructor studio route.',
    };
    const created = await apiRequest(ctx, ctx.instructorToken, 'POST', '/api/studio/save/', payload);
    assert(created.status === 200 && created.json && created.json.id, `Instructor studio save for Exam failed HTTP ${created.status}`, { status: created.status });
    const examId = created.json.id;
    const pw = await demoPasswordFromLogin(page);
    if (!ctx.secrets.includes(pw)) ctx.secrets.push(pw);
    const login = await signIn(page, ctx, 'student', pw);
    const studentToken = login.token || await getActiveToken(page);
    assert(studentToken, 'Student token missing for Exam check');
    const spyExamBefore = await readSpy(page);
    const mountCountsBefore = Object.fromEntries(MODULE_KEYS.map((key) => [key, spyExamBefore && spyExamBefore.modules[key] ? spyExamBefore.modules[key].records.length : 0]));
    const examDetail = await apiRequest(ctx, studentToken, 'GET', `/api/labs/${examId}/`);
    assert(examDetail.status === 200 && examDetail.json, `Student exam detail HTTP ${examDetail.status}`);
    const raw = examDetail.text || '';
    const leakIssues = [];
    if (/"expected"\s*:/.test(raw)) leakIssues.push('raw detail exposes expected');
    if (/"wave"\s*:/.test(raw) || /"drive"\s*:/.test(raw) || /"ac"\s*:/.test(raw)) leakIssues.push('raw detail exposes reference waveform');
    if (examDetail.json.simulation && examDetail.json.simulation.redacted !== true) leakIssues.push('exam simulation not redacted');
    for (const reading of examDetail.json.readings || []) {
      if ('expected' in reading || 'tolerance' in reading || 'limit' in reading) leakIssues.push('exam reading exposes expected/tolerance');
    }
    assert(leakIssues.length === 0, `Exam detail leaks targets: ${leakIssues.join('; ')}`, { leakIssues });
    const library = await apiRequest(ctx, studentToken, 'GET', '/api/labs/');
    const examCard = library.json && Array.isArray(library.json.items) ? library.json.items.find((item) => item.id === examId) : null;
    assert(examCard && examCard.mode === 'exam' && Array.isArray(examCard.mini) && examCard.mini.length === 0, 'Exam card missing from student library or leaks mini waveform');
    for (const reading of [null, 1.69]) {
      const response = await apiRequest(ctx, studentToken, 'POST', `/api/labs/${examId}/rc-preview/`, { resistance_ohm: 1000, frequency_hz: 1000, reading_vpp: reading });
      assert(response.status !== 200 && [400, 403, 404].includes(response.status), `Exam rc-preview should be rejected, got HTTP ${response.status}`);
      assert(response.json && typeof response.json.detail === 'string' && response.json.detail.trim(), 'Exam rc-preview rejection lacks safe detail string');
      assert(!/Unknown operation/i.test(response.text || ''), 'Exam rc-preview hit route-missing response');
      for (const token of ['"output_vpp"', '"input_band"', '"output_band"', '"drive"', '"wave"', '"verdict"', '"suggested_hz"']) {
        assert(!(response.text || '').includes(token), `Exam rejection leaked ${token}`);
      }
    }
    // UI: open Other labs and the Exam card; no S2 tools/modules may mount outside eligible Practice.
    await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 12000 });
    const homeExam = await page.evaluate(() => ({
      tools: document.querySelectorAll('[data-s2="tools"]').length,
      modules: document.querySelectorAll('[data-s2="coach"], [data-s2="challenge"], [data-s2="compare"], [data-s2="recap"]').length,
    }));
    assert(homeExam.tools === 0 && homeExam.modules === 0, `S2 tools visible on exam/home view: ${JSON.stringify(homeExam)}`);
    const otherBtn = page.locator('[data-s1="other-labs"]').first();
    if (await otherBtn.count() && await otherBtn.isVisible().catch(() => false)) await otherBtn.click();
    await sleep(260);
    const openedExam = await page.evaluate((id) => {
      const buttons = [...document.querySelectorAll('#main button')];
      const target = buttons.find((button) => (button.getAttribute('onclick') || '').trim() === `openLab(${id})` || (button.getAttribute('onclick') || '').includes(`openLab(${id})`));
      if (!target) return false;
      target.click();
      return true;
    }, examId);
    let examBenchS2 = { tools: 0, modules: 0 };
    if (openedExam) {
      await page.waitForSelector('.tabs', { state: 'visible', timeout: 12000 });
      await sleep(220);
      examBenchS2 = await page.evaluate(() => ({
        tools: document.querySelectorAll('[data-s2="tools"]').length,
        modules: document.querySelectorAll('[data-s2="coach"], [data-s2="challenge"], [data-s2="compare"], [data-s2="recap"]').length,
        workspace: Boolean(document.querySelector('[data-s1="workspace"]')),
        tabs: document.querySelectorAll('.tabs button').length,
      }));
      assert(!examBenchS2.workspace && examBenchS2.tools === 0 && examBenchS2.modules === 0, `Exam bench unexpectedly mounted student S2 tools/workspace: ${JSON.stringify(examBenchS2)}`);
      await recordShot(ctx, page, 's2-exam-no-tools-1366.png');
      const back = page.locator('#main button').filter({ hasText: /All experiments|My labs|Back to/i }).first();
      if (await back.count() && await back.isVisible().catch(() => false)) {
        await back.click();
        await page.waitForSelector('[data-s1="home"]', { state: 'visible', timeout: 10000 });
      }
    }
    const spy = await readSpy(page);
    const mountCountsAfter = Object.fromEntries(MODULE_KEYS.map((key) => [key, spy && spy.modules[key] ? spy.modules[key].records.length : 0]));
    const newMounts = MODULE_KEYS.filter((key) => mountCountsAfter[key] !== mountCountsBefore[key]);
    assert(newMounts.length === 0, `S2 modules mounted outside eligible Practice during Exam flow: ${newMounts.join(', ')}`, { mountCountsBefore, mountCountsAfter });
    evidence.exam = { examId, studentDetailStatus: examDetail.status, examCardMode: examCard.mode, previewRejected: true, openedExam, examBenchS2, mountCountsBefore, mountCountsAfter };
    return { summary: 'Exam created through real instructor route; student detail/card leak nothing; rc-preview rejected with safe detail; student exam view has zero S2 tools/modules', examId, openedExam };
  });

  await run.check('s2.network_and_design_audit', async () => {
    await sleep(280);
    const auditSpy = await readSpy(page);
    const moduleExportsNow = {};
    for (const key of MODULE_KEYS) {
      const mod = auditSpy && auditSpy.modules ? auditSpy.modules[key] : null;
      moduleExportsNow[key] = mod && mod.exports ? { present: true, keys: mod.exports.keys, mountType: mod.exports.mountType } : { present: false };
    }
    const report = missingContractReport({ assets: evidence.assets || {}, moduleExports: moduleExportsNow, hooks: hooksPresence });
    const problems = [];
    const staticLoaded = new Map(ctx.network.filter((item) => item.path.startsWith('/static/')).map((item) => [item.path, item.status]));
    for (const asset of S2_ASSETS) {
      if (staticLoaded.get(asset) !== 200) problems.push(`missing S2 asset ${asset} (status ${staticLoaded.get(asset) || 'not requested'})`);
    }
    if (!report.ok) problems.push(`S2 contract incomplete: ${JSON.stringify(report)}`);
    const networkEvents = {
      externalRequests: ctx.externalRequests,
      requestFailures: ctx.requestFailures,
      badResponses: ctx.network.filter((item) => item.status >= 400).map((item) => ({ status: item.status, method: item.method, path: item.path })),
      pageErrors: ctx.pageErrors,
      consoleErrors: ctx.consoleErrors,
      downloads: ctx.downloads,
      popups: ctx.popups,
    };
    const networkProblems = auditNetwork(networkEvents);
    for (const problem of networkProblems) problems.push(problem);
    if (ctx.dialogs.length) problems.push(`unexpected browser dialogs: ${JSON.stringify(ctx.dialogs.slice(0, 3))}`);
    const pendingPreview = ctx.previewLog.filter((item) => !item.done);
    if (pendingPreview.length) problems.push(`${pendingPreview.length} preview request(s) still pending`);
    for (const entry of ctx.previewLog) {
      await entry.promise.catch(() => {});
      if (!entry.responseJson || entry.status !== 200) continue;
      const body = entry.requestJson;
      if (!body || body.reading_vpp == null) {
        const issues = validatePreviewResponse(entry.responseJson, body?.resistance_ohm, body?.frequency_hz, null);
        for (const issue of issues) problems.push(`preview payload invalid: ${issue}`);
      }
    }
    const expectedMeasures = ctx.savedCount;
    if (ctx.measureLog.length !== expectedMeasures) problems.push(`browser /measure/ count ${ctx.measureLog.length}, expected ${expectedMeasures}`);
    const finalDb = dbSnapshot(ctx, tools, 'student', ctx.rcId);
    if (finalDb.measurement_count !== expectedMeasures) problems.push(`final DB measurement count ${finalDb.measurement_count}, expected ${expectedMeasures}`);
    if (finalDb.other_measurements !== 0) problems.push(`measurements appeared for other student/lab: ${finalDb.other_measurements}`);
    // Design/accessibility scan captured while tools/modules were visible.
    await ensureHome(page, ctx).catch(() => {});
    const auditSpyDesign = await readSpy(page);
    const design = state.designS2 || await page.evaluate(() => {
      const roots = [...document.querySelectorAll('[data-s2]')];
      const styles = [];
      let text = '';
      for (const root of roots) {
        const r = root.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) continue;
        text += ` ${root.innerText || ''}`;
        for (const el of [root, ...root.querySelectorAll('*')].slice(0, 250)) {
          const cs = getComputedStyle(el);
          if (cs.backgroundImage && cs.backgroundImage !== 'none') styles.push(cs.backgroundImage);
        }
      }
      return { visibleS2Count: 1, styles, text: text.slice(0, 4000), opens: 0 };
    });
    design.opens = Math.max(design.opens || 0, auditSpyDesign ? auditSpyDesign.opens : 0);
    for (const issue of emojiProblems(design.text)) problems.push(issue);
    for (const issue of gradientProblems(design.styles)) problems.push(issue);
    for (const issue of validateS2TextContracts(design.text)) problems.push(issue);
    if (design.opens > 0) problems.push(`window.open attempted ${design.opens} time(s)`);
    if (ctx.pageErrors.length) problems.push(`browser page errors: ${JSON.stringify(ctx.pageErrors.slice(0, 2))}`);
    if (ctx.consoleErrors.length) problems.push(`browser console errors: ${JSON.stringify(ctx.consoleErrors.slice(0, 2))}`);
    const serverLog = ctx.server && ctx.server.log ? ctx.server.log() : '';
    const previewLogProof = ctx.rcId ? (serverLog.match(new RegExp(`/api/labs/${ctx.rcId}/rc-preview/`, 'g')) || []).length : 0;
    const measureLogProof = ctx.rcId ? (serverLog.match(new RegExp(`/api/labs/${ctx.rcId}/measure/`, 'g')) || []).length : 0;
    if (ctx.rcId && previewLogProof < 3) problems.push(`Django log recorded only ${previewLogProof} preview requests`);
    if (expectedMeasures > 0 && measureLogProof < 1) problems.push('Django log recorded no explicit /measure/ request');
    if (ctx.savedCount > 0 && measureLogProof !== expectedMeasures) problems.push(`Django log measure proof ${measureLogProof} != expected ${expectedMeasures}`);
    evidence.audit = {
      assets: Object.fromEntries(S2_ASSETS.map((a) => [a, staticLoaded.get(a) || 0])),
      contractReport: report,
      networkProblems,
      previewRequests: ctx.previewLog.length,
      measureRequests: ctx.measureLog.length,
      expectedMeasures,
      previewLogProof,
      measureLogProof,
      finalDb,
      design,
      screenshots: ctx.artifacts.filter((item) => item.type === 'screenshot').length,
    };
    assert(problems.length === 0, `S2 network/contract/design audit failed: ${problems.slice(0, 8).join('; ')}`, { problems, report });
    await recordShot(ctx, page, 's2-final-home-1366.png');
    return { summary: `network clean: 0 external, 0 errors, 0 downloads; ${ctx.previewLog.length} real preview HTTP calls and ${ctx.measureLog.length} explicit measure call proven in Django log; assets/contract complete`, previewRequests: ctx.previewLog.length, measureRequests: ctx.measureLog.length };
  });
}

/* -------------------------------------------------------------------------- */
/* Summary, orchestration, CLI                                                */
/* -------------------------------------------------------------------------- */

function finalizeManifest(run, manifest, rootReason) {
  for (const id of manifest) {
    if (!run.see.has(id)) run.block(id, rootReason || 'not executed before run ended');
  }
}

function buildSummary(run, ctx, tools, portInfo, exitCode, fatalError) {
  const counts = { pass: 0, fail: 0, blocked: 0 };
  for (const item of run.checks) counts[item.status] = (counts[item.status] || 0) + 1;
  const gitHead = runSync('git', ['rev-parse', 'HEAD'], { timeoutMs: 10000 });
  const gitBranch = runSync('git', ['branch', '--show-current'], { timeoutMs: 10000 });
  const summary = {
    schema: 'scopesense.s2.acceptance.v1',
    mode: ctx.mode,
    runId: ctx.runId,
    startedAt: ctx.startedAt,
    finishedAt: new Date().toISOString(),
    durationMs: Date.now() - ctx.startMs,
    exitCode,
    ok: exitCode === 0,
    git: { branch: (gitBranch.stdout || '').trim(), commit: (gitHead.stdout || '').trim() },
    environment: {
      os: process.platform,
      node: process.versions.node,
      python: tools.python,
      chrome: tools.chrome,
      ngspice: tools.ngspice,
      port: portInfo.port,
      preferredPortBusy: portInfo.preferredBusy,
      baseUrl: ctx.baseUrl || null,
      freshScopeHome: ctx.scopeHome ? path.relative(ROOT, ctx.scopeHome).replace(/\\/g, '/') : null,
      demo: ctx.demoInfo || null,
    },
    requiredChecks: INTEGRATED_CHECKS,
    counts,
    checks: run.checks,
    timings: {
      phases: run.phaseTimings,
      previewRequests: ctx.previewLog.map((item) => ({
        method: item.method, path: item.path, status: item.status, latencyMs: item.latencyMs, totalMs: item.totalMs,
        request: item.requestJson ? { resistance_ohm: item.requestJson.resistance_ohm, frequency_hz: item.requestJson.frequency_hz, reading_vpp: item.requestJson.reading_vpp === undefined ? null : item.requestJson.reading_vpp } : null,
        verdict: item.responseJson ? item.responseJson.verdict : null,
        output_vpp: item.responseJson ? item.responseJson.output_vpp : null,
      })),
      measureRequests: ctx.measureLog.map((item) => ({
        method: item.method, path: item.path, status: item.status, totalMs: item.totalMs,
        request: item.requestJson,
        response: item.responseJson ? { status: item.responseJson.status, value: item.responseJson.value, attempts: item.responseJson.attempts } : null,
      })),
    },
    artifacts: ctx.artifacts,
    evidence: ctx.evidence || {},
    notes: run.notes,
    browserErrors: {
      pageErrors: ctx.pageErrors,
      consoleErrors: ctx.consoleErrors,
      requestFailures: ctx.requestFailures,
      externalRequests: ctx.externalRequests,
      downloads: ctx.downloads,
      popups: ctx.popups,
      dialogs: ctx.dialogs,
    },
    fatalError: fatalError ? redactString(fatalError, ctx.secrets) : null,
  };
  return redactDeep(summary, ctx.secrets);
}

function writeSummary(run, ctx, tools, portInfo, exitCode, fatalError) {
  const summary = buildSummary(run, ctx, tools, portInfo, exitCode, fatalError);
  fs.mkdirSync(path.dirname(ctx.summaryPath), { recursive: true });
  fs.writeFileSync(ctx.summaryPath, `${JSON.stringify(summary, null, 2)}\n`, 'utf8');
  try { fs.writeFileSync(ctx.latestPath, `${JSON.stringify(summary, null, 2)}\n`, 'utf8'); } catch (_) { /* best effort */ }
  return summary;
}

function parseArgs(argv) {
  const options = { mode: null, selfTest: false, port: null, keepProfile: false };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--integrated' || arg === '--self-test') {
      if (arg === '--self-test') options.selfTest = true;
      else {
        if (options.mode) throw new Error('Choose only one of --integrated or --self-test');
        options.mode = 'integrated';
      }
    } else if (arg === '--port' || arg.startsWith('--port=')) {
      const value = arg === '--port' ? argv[++i] : arg.slice('--port='.length);
      const port = Number(value);
      if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('--port must be an integer between 1024 and 65535');
      options.port = port;
    } else if (arg === '--keep-profile') {
      options.keepProfile = true;
    } else if (arg === '--help' || arg === '-h') {
      options.help = true;
    } else {
      throw new Error(`Unknown argument: ${arg}`);
    }
  }
  return options;
}

function usage() {
  console.log(`Usage:
  node tools/test_s2_acceptance.js --self-test
  node tools/test_s2_acceptance.js --integrated [--port 8926] [--keep-profile]

Run after . .\\tmp\\env.ps1 in this checkout. Artifacts go under tmp/s2-acceptance and tmp/shots.`);
}

async function prepareEnvironment(run, ctx, tools, port) {
  const env = sanitizeChildEnv(tools, ctx, port);
  ctx.childEnv = env;
  const migrate = runSync(tools.python, ['manage.py', 'migrate', '--noinput'], { env, timeoutMs: 120000 });
  run.recordPhase('django.migrate', migrate.durationMs);
  if (migrate.status !== 0) throw new Error(`Django migrate failed: ${redactString(migrate.stderr || migrate.stdout, ctx.secrets).slice(0, 1200)}`);
  const demo = runSync(tools.python, ['manage.py', 'demo'], { env, timeoutMs: 180000 });
  run.recordPhase('django.demo', demo.durationMs);
  if (demo.status !== 0) throw new Error(`Django demo failed: ${redactString(demo.stderr || demo.stdout, ctx.secrets).slice(0, 1200)}`);
  const simulated = (demo.stdout.match(/^Simulated /gm) || []).length;
  ctx.demoInfo = { simulatedLines: simulated, freshScopeHome: true };
  if (!fs.existsSync(path.join(ctx.scopeHome, 'scope.sqlite3'))) throw new Error('Fresh isolated SQLite database was not created');
  return { simulated, migrateMs: migrate.durationMs, demoMs: demo.durationMs };
}

async function startServer(run, ctx, tools, port) {
  const spawnStart = Date.now();
  const proc = spawn(tools.python, ['manage.py', 'runserver', `127.0.0.1:${port}`, '--noreload'], {
    cwd: ROOT, env: ctx.childEnv, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
  });
  let serverLog = '';
  const appendLog = (chunk) => { serverLog = (serverLog + chunk.toString('utf8')).slice(-300000); };
  proc.stdout.on('data', appendLog);
  proc.stderr.on('data', appendLog);
  const server = { proc, pid: proc.pid, log: () => serverLog, exited: false, exitCode: null };
  proc.on('exit', (code) => { server.exited = true; server.exitCode = code; });
  ctx.server = server;
  let ready = false;
  let lastError = '';
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline && !server.exited) {
    try {
      const response = await fetch(`${ctx.baseUrl}/`, { signal: AbortSignal.timeout(1500) });
      if (response.status === 200) { ready = true; break; }
      lastError = `status ${response.status}`;
    } catch (error) { lastError = error.message; }
    await sleep(150);
  }
  run.recordPhase('django.server_ready', Date.now() - spawnStart);
  if (!ready) throw new Error(`Django server did not become ready on ${ctx.baseUrl}: ${lastError}; tail: ${redactString(serverLog, ctx.secrets).slice(-800)}`);
  return { summary: `Django ${proc.pid} ready on loopback ${port}`, pid: proc.pid, readyMs: Date.now() - spawnStart };
}

async function main() {
  let options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (error) {
    console.error(String(error.message || error));
    usage();
    return 2;
  }
  if (options.help) { usage(); return 0; }
  if (options.selfTest && options.mode) { console.error('Choose either --self-test or --integrated'); return 2; }
  if (options.selfTest) {
    const result = runSelfTest();
    console.log(JSON.stringify({ mode: 'self-test', ...result }, null, 2));
    return result.failed === 0 ? 0 : 1;
  }
  if (!options.mode) { usage(); return 2; }
  if (!chromium) {
    console.error(`Playwright runner is unavailable; source tmp/env.ps1 so NODE_PATH resolves the installed runner (${playwrightLoadError && playwrightLoadError.message})`);
    return 2;
  }
  for (const dir of [RUNS_ROOT, SHOTS_ROOT]) fs.mkdirSync(dir, { recursive: true });
  const ctx = createContext(options);
  const run = new Run(ctx);
  const tools = resolveTools();
  let portInfo = { port: 0, preferredBusy: false };
  let exitCode = 1;
  let fatalError = null;
  const manifest = INTEGRATED_CHECKS;
  try {
    assert(tools.python, 'Python runtime not found (source tmp/env.ps1 or set S1_PYTHON)');
    assert(tools.ngspice, 'ngspice executable not found (source tmp/env.ps1)');
    assert(tools.chrome, 'Local Chrome executable not found (source tmp/env.ps1)');
    const preferred = options.port ?? (process.env.S2_ACCEPTANCE_PORT ? Number(process.env.S2_ACCEPTANCE_PORT) : 8926);
    portInfo = await findFreePort(preferred);
    if (portInfo.preferredBusy) run.note(`Preferred port ${preferred} was busy; used free loopback port ${portInfo.port} instead.`);
    ctx.baseUrl = `http://127.0.0.1:${portInfo.port}`;
    ctx.origin = ctx.baseUrl;
    const self = runSelfTest();
    await run.check('setup.self_tests', async () => {
      assert(self.failed === 0, `S2 self-tests failed: ${JSON.stringify(self.results.filter((item) => item.status === 'fail'))}`);
      return { summary: `${self.passed}/${self.total} independent self-test checks passed`, passed: self.passed, total: self.total };
    });
    await run.check('setup.django_migrate_demo', async () => {
      const prep = await prepareEnvironment(run, ctx, tools, portInfo.port);
      return { summary: `fresh migrations + demo (${prep.simulated} ngspice simulations) in tmp/`, ...prep };
    });
    await run.check('setup.django_server', async () => {
      assert(ctx.demoInfo, 'Django setup did not complete');
      return startServer(run, ctx, tools, portInfo.port);
    });
    let mainPage = null;
    await run.check('setup.local_chrome', async () => {
      const launched = await launchChrome(run, ctx, tools);
      mainPage = launched.context.pages()[0] || await launched.context.newPage();
      await mainPage.setViewportSize({ width: 1366, height: 768 });
      attachPageMonitoring(ctx, mainPage, 'main');
      ctx.pages.push(mainPage);
      const ua = await mainPage.evaluate(() => navigator.userAgent);
      return { summary: `local headless Chrome ${launched.proc.pid} connected over loopback CDP`, pid: launched.proc.pid, userAgent: redactString(ua, ctx.secrets) };
    });
    assert(mainPage, 'Chrome page unavailable');
    await runIntegrated(run, ctx, tools, mainPage);
    finalizeManifest(run, manifest, 'not implemented or unreachable in this run');
    const counts = { pass: 0, fail: 0, blocked: 0 };
    for (const item of run.checks) counts[item.status] = (counts[item.status] || 0) + 1;
    exitCode = counts.fail === 0 && counts.blocked === 0 && run.checks.length === manifest.length ? 0 : 1;
  } catch (error) {
    fatalError = redactString(error && error.message ? error.message : String(error), ctx.secrets);
    console.error(`FATAL ${fatalError}`);
    finalizeManifest(run, manifest, `run stopped: ${fatalError}`);
    exitCode = 1;
  } finally {
    await cleanupContext(ctx);
    const summary = writeSummary(run, ctx, tools, portInfo, exitCode, fatalError);
    const display = {
      mode: summary.mode,
      runId: summary.runId,
      ok: summary.ok,
      exitCode: summary.exitCode,
      counts: summary.counts,
      summaryPath: path.relative(ROOT, ctx.summaryPath).replace(/\\/g, '/'),
      screenshots: summary.artifacts.filter((item) => item.type === 'screenshot').length,
      failures: summary.checks.filter((item) => item.status !== 'pass').slice(0, 24).map((item) => ({ id: item.id, status: item.status, error: item.error })),
    };
    console.log(JSON.stringify(redactDeep(display, ctx.secrets), null, 2));
  }
  return exitCode;
}

if (require.main === module) {
  main().then((code) => { process.exitCode = code; }).catch((error) => {
    console.error(redactString(error && error.stack ? error.stack : error));
    process.exitCode = 1;
  });
}

module.exports = {
  MODULE_KEYS,
  MODULE_INFO: MODULES,
  S2_ASSETS,
  S2_REQUIRED_HOOKS,
  STATE_KEYS,
  HISTORY_KEYS,
  BRIDGE_METHODS,
  missingContractReport,
  stateSummaryProblems,
  validateHistoryEntry,
  validateHistoryList,
  validateBridgeCallRecord,
  validatePreviewResponse,
  auditNetwork,
  speechProblems,
  toolStateProblems,
  emojiProblems,
  gradientProblems,
  validateS2TextContracts,
  runSelfTest,
  redactString,
  redactDeep,
};

/* Experimental Bode Studio: local CSV measurements, theory comparison and synchronized plots. */
const BS_MAX_FILES = 40;
const BS_MIN_CONFIDENCE = 0.35;

const bsState = {
  key: null,
  policySignature: '',
  files: [],
  nextFileId: 1,
  dataset: null,
  discovering: false,
  discoverySeq: 0,
  discoveryError: '',
  inputChannel: '',
  outputChannel: '',
  points: [],
  nextPointId: 1,
  errors: [],
  experimental: null,
  theory: null,
  comparison: null,
  theoryHidden: false,
  theoryMessage: '',
  analysisError: '',
  manualDraft: { frequency: '', gain: '', phase: '', confidence: '1' },
  manualError: '',
  circuitType: 'auto',
  gainTolerance: 1,
  phaseTolerance: 10,
  busySweep: false,
  sweepSeq: 0,
  analyzing: false,
  analysisSeq: 0,
  view: null,
  hoverLogF: null,
  hoverPanel: null,
  pendingFiles: null,
  resizeObserver: null,
  lastPlotData: null,
  savedRevision: 0,
  savedAt: null,
  saveStatus: 'loading',
  saveError: '',
  conflict: null,
  saving: false,
  pendingSave: false,
  autosaveTimer: null,
  retryTimer: null,
  localMutationSeq: 0,
  loadSeq: 0,
  loaded: false,
  notes: '',
  channelMetadata: [],
  sourceFiles: [],
  validatedLoopGain: false,
  lastExport: null,
};

function bsEsc(value) {
  if (typeof esc === 'function') return esc(value);
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}

function bsNum(value, digits = 3) {
  if (value == null || value === '') return '—';
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  if (number === 0) return '0';
  const abs = Math.abs(number);
  if (abs >= 10000 || abs < 0.001) return number.toExponential(Math.max(1, digits - 1)).replace(/\.?0+e/, 'e');
  return String(Number(number.toPrecision(digits)));
}

function bsFreq(value) {
  if (value == null || value === '') return '—';
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) return '—';
  if (number >= 1e9) return `${bsNum(number / 1e9, 4)} GHz`;
  if (number >= 1e6) return `${bsNum(number / 1e6, 4)} MHz`;
  if (number >= 1e3) return `${bsNum(number / 1e3, 4)} kHz`;
  return `${bsNum(number, 4)} Hz`;
}

function bsBytes(size) {
  const number = Number(size) || 0;
  if (number >= 1024 * 1024) return `${(number / (1024 * 1024)).toFixed(1)} MB`;
  if (number >= 1024) return `${(number / 1024).toFixed(1)} KB`;
  return `${number} B`;
}

function bsLabKey() {
  if (typeof lab === 'undefined' || !lab) return '';
  const assignment = (typeof currentAssignment !== 'undefined' && currentAssignment)
    ? `:${currentAssignment.id}:${currentAssignment.active_section_id || ''}` : '';
  return `${(typeof user !== 'undefined' && user) ? user.name : ''}:${lab.id}${assignment}`;
}

function bsResetState(key) {
  if (bsState.resizeObserver) {
    bsState.resizeObserver.disconnect();
    bsState.resizeObserver = null;
  }
  if (bsState.autosaveTimer) clearTimeout(bsState.autosaveTimer);
  if (bsState.retryTimer) clearTimeout(bsState.retryTimer);
  const pending = bsState.pendingFiles;
  Object.assign(bsState, {
    key,
    policySignature: '',
    files: [],
    nextFileId: 1,
    dataset: null,
    discovering: false,
    discoverySeq: bsState.discoverySeq + 1,
    discoveryError: '',
    inputChannel: '',
    outputChannel: '',
    points: [],
    nextPointId: 1,
    errors: [],
    experimental: null,
    theory: null,
    comparison: null,
    theoryHidden: false,
    theoryMessage: '',
    analysisError: '',
    manualDraft: { frequency: '', gain: '', phase: '', confidence: '1' },
    manualError: '',
    circuitType: 'auto',
    gainTolerance: 1,
    phaseTolerance: 10,
    busySweep: false,
    sweepSeq: bsState.sweepSeq + 1,
    analyzing: false,
    analysisSeq: bsState.analysisSeq + 1,
    view: null,
    hoverLogF: null,
    hoverPanel: null,
    pendingFiles: pending,
    lastPlotData: null,
    savedRevision: 0,
    savedAt: null,
    saveStatus: 'loading',
    saveError: '',
    conflict: null,
    saving: false,
    pendingSave: false,
    autosaveTimer: null,
    retryTimer: null,
    localMutationSeq: 0,
    loadSeq: bsState.loadSeq + 1,
    loaded: false,
    notes: '',
    channelMetadata: [],
    sourceFiles: [],
    validatedLoopGain: false,
    lastExport: null,
  });
}

function bsPolicySignature() {
  const currentLab = typeof lab !== 'undefined' && lab ? lab : null;
  const assignment = typeof currentAssignment !== 'undefined' && currentAssignment ? currentAssignment : null;
  const policy = currentLab?.policy || {};
  const assignmentPolicy = assignment?.policy || {};
  return JSON.stringify([
    currentLab?.id ?? null,
    currentLab?.mode || '',
    Boolean(currentLab?.submitted_at),
    Boolean(policy.results_released),
    policy.hide_expected !== false,
    Boolean(policy.allow_photo_metrics),
    Boolean(policy.allow_exploration),
    assignment?.id ?? null,
    assignment?.active_section_id ?? null,
    Boolean(assignment?.submitted_at),
    Boolean(assignmentPolicy.results_released),
    assignmentPolicy.hide_expected !== false,
  ]);
}

function bsPolicyState() {
  const locked = typeof isExamLocked === 'function' && typeof lab !== 'undefined' && lab ? isExamLocked(lab) : false;
  const hidden = typeof isExpectedHidden === 'function' && typeof lab !== 'undefined' && lab ? isExpectedHidden(lab) : false;
  const allowCsv = !(locked && lab && !lab.policy?.allow_photo_metrics);
  const submitted = Boolean(
    (typeof lab !== 'undefined' && lab && lab.submitted_at) ||
    (typeof currentAssignment !== 'undefined' && currentAssignment && currentAssignment.submitted_at)
  );
  const readOnly = Boolean(locked && submitted);
  return { locked, hidden, allowCsv, submitted, readOnly };
}

function bodeStudioHtml() {
  return `<section class="card bode-studio" id="bode-studio" aria-label="Experimental Bode Studio">
  <div class="bode-studio-head">
    <div>
      <div class="tag">Experimental analysis</div>
      <h2>Experimental Bode Studio</h2>
      <p>Import one or more two-channel CSV captures or enter measured points. Compare your measurements with the approved lab simulation and inspect magnitude, phase, cutoff and bandwidth.</p>
    </div>
  </div>
  <div id="bode-studio-body"></div>
</section>`;
}

function bodeStudioLauncherHtml() {
  return `<section class="card bode-launcher" id="bode-studio-launcher">
    <div class="tag">Two-channel measurements</div>
    <h2>Experimental Bode Studio</h2>
    <p>Use Bode Studio for two-channel gain/phase analysis, multi-frequency sweeps, cutoff/bandwidth extraction and theory comparison. The uploader above remains for single-channel scope waveform checks.</p>
    <div class="actions"><button type="button" onclick="bodeStudioOpen()">Open Bode Studio</button></div>
    <label class="bode-file-input">Quick upload CSV file(s) and open Bode Studio
      <input type="file" id="bodeQuickFiles" accept=".csv,.tsv,.txt,text/csv" multiple onchange="bodeStudioQuickUpload(this.files)">
    </label>
  </section>`;
}

function bodeStudioOpen() {
  if (typeof currentAssignment !== 'undefined' && currentAssignment) {
    if (typeof switchAssignmentTab === 'function') switchAssignmentTab(3);
  } else if (typeof bench === 'function') {
    tab = 3;
    bench();
  }
  setTimeout(() => {
    const root = $('bode-studio');
    if (root) root.scrollIntoView({ block: 'start', behavior: 'smooth' });
    if (typeof initBodeStudio === 'function') initBodeStudio();
  }, 90);
}

function bodeStudioQuickUpload(files) {
  const list = Array.from(files || []);
  if (!list.length) return;
  bsState.pendingFiles = list;
  bodeStudioOpen();
}

function initBodeStudio() {
  if (!$('bode-studio')) return;
  const key = bsLabKey();
  const signature = bsPolicySignature();
  const changed = bsState.key !== key;
  if (changed) bsResetState(key);
  const policyChanged = !changed && Boolean(bsState.policySignature) && bsState.policySignature !== signature;
  bsState.policySignature = signature;
  if (bsState.pendingFiles) {
    const pending = bsState.pendingFiles;
    bsState.pendingFiles = null;
    bsSetFiles(pending);
    bsRefreshRevisionOnly();
    return;
  }
  bsRenderStudio();
  if (changed || policyChanged || !bsState.loaded) bsLoadSession();
}

function bsContextPayload() {
  const context = {};
  if (typeof currentAssignment !== 'undefined' && currentAssignment) {
    context.assignment_id = currentAssignment.id;
    context.section_id = currentAssignment.active_section_id || null;
  } else if (typeof lab !== 'undefined' && lab && lab.section_id) {
    context.section_id = lab.section_id;
  }
  return context;
}

function bsLocalDraftKey() {
  return `scopesense.bode.draft.v1.${bsLabKey()}`;
}

function bsPointPersist(point) {
  const payload = bsPointPayload(point);
  payload.manual = Boolean(point.manual);
  payload.reliable = point.reliable !== false;
  if (point.warnings && point.warnings.length) payload.warnings = point.warnings.slice(0, 8);
  return payload;
}

function bsBuildStateSnapshot() {
  return {
    version: 1,
    points: bsState.points.map(bsPointPersist),
    input_channel: bsState.inputChannel || '',
    output_channel: bsState.outputChannel || '',
    circuit_type: bsState.circuitType || 'auto',
    gain_tolerance_db: bsState.gainTolerance,
    phase_tolerance_deg: bsState.phaseTolerance,
    duplicate_tolerance: 0.001,
    min_confidence: BS_MIN_CONFIDENCE,
    validated_loop_gain: Boolean(bsState.validatedLoopGain),
    notes: bsState.notes || '',
    channel_metadata: bsState.channelMetadata || [],
    source_files: bsState.sourceFiles || [],
  };
}

function bsStateFingerprint() {
  return JSON.stringify(bsBuildStateSnapshot());
}

function bsSaveLocalDraft(dirty, baseRevision) {
  try {
    const key = bsLocalDraftKey();
    if (!key) return;
    localStorage.setItem(
      key,
      JSON.stringify({
        dirty: Boolean(dirty),
        baseRevision: baseRevision == null ? bsState.savedRevision : baseRevision,
        savedAt: bsState.savedAt,
        updatedAt: new Date().toISOString(),
        snapshot: bsBuildStateSnapshot(),
        experimental: bsState.experimental || null,
      })
    );
  } catch (error) {
    // Local storage may be unavailable or full; the in-memory state still remains intact.
  }
}

function bsReadLocalDraft() {
  try {
    const raw = localStorage.getItem(bsLocalDraftKey());
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch (error) {
    return null;
  }
}

function bsClearLocalDraft() {
  try {
    localStorage.removeItem(bsLocalDraftKey());
  } catch (error) {
    // ignore storage failures
  }
}

function bsApplySnapshot(snapshot, experimental) {
  const data = snapshot && typeof snapshot === 'object' ? snapshot : {};
  bsState.points = Array.isArray(data.points)
    ? data.points.map((point) => ({ ...point, id: bsState.nextPointId++ }))
    : [];
  bsState.inputChannel = data.input_channel || '';
  bsState.outputChannel = data.output_channel || '';
  bsState.circuitType = data.circuit_type || 'auto';
  if (Number.isFinite(Number(data.gain_tolerance_db))) bsState.gainTolerance = Number(data.gain_tolerance_db);
  if (Number.isFinite(Number(data.phase_tolerance_deg))) bsState.phaseTolerance = Number(data.phase_tolerance_deg);
  bsState.validatedLoopGain = Boolean(data.validated_loop_gain);
  bsState.notes = typeof data.notes === 'string' ? data.notes : '';
  bsState.channelMetadata = Array.isArray(data.channel_metadata) ? data.channel_metadata : [];
  bsState.sourceFiles = Array.isArray(data.source_files) ? data.source_files : [];
  bsState.experimental = experimental || null;
  bsState.theory = null;
  bsState.comparison = null;
  bsState.errors = [];
  bsState.analysisError = '';
  bsState.view = null;
  bsState.hoverLogF = null;
  bsState.hoverPanel = null;
  bsState.lastPlotData = null;
}

function bsApplyServerSession(response, { recoveredDraft = null } = {}) {
  const policy = bsPolicyState();
  if (recoveredDraft) {
    bsApplySnapshot(recoveredDraft.snapshot, recoveredDraft.experimental);
    bsState.savedRevision = Number(recoveredDraft.baseRevision || response.revision || 0);
    bsState.savedAt = response.saved_at || null;
    bsState.saveStatus = 'dirty';
  } else {
    bsApplySnapshot(response.state, response.state?.experimental);
    bsState.savedRevision = Number(response.revision || 0);
    bsState.savedAt = response.saved_at || null;
    bsState.saveStatus = response.exists ? 'saved' : 'saved';
  }
  bsState.theoryHidden = Boolean(response.theory_hidden || policy.hidden);
  bsState.theoryMessage = response.theory_message || '';
  bsState.conflict = null;
  bsState.loaded = true;
  if (bsState.points.length) {
    if (bsPolicyState().readOnly) {
      // Submitted Exam sessions reject compare requests; keep the server-stored
      // experimental analysis returned by bode-load instead of wiping it.
      bsState.analyzing = false;
    } else {
      bsRunAnalysis({ fromLoad: true });
    }
  }
}

async function bsLoadSession({ forceServer = false } = {}) {
  if (!$('bode-studio')) return;
  const key = bsLabKey();
  const seq = ++bsState.loadSeq;
  const mutationAtStart = bsState.localMutationSeq;
  bsState.loaded = false;
  bsState.saveStatus = 'loading';
  bsRefreshPersistenceUi();
  let response;
  try {
    response = await act('bode-load', { ...bsContextPayload() });
  } catch (error) {
    if (seq !== bsState.loadSeq || key !== bsLabKey()) return;
    const draft = forceServer ? null : bsReadLocalDraft();
    if (draft && draft.dirty) {
      bsApplySnapshot(draft.snapshot, draft.experimental);
      bsState.savedRevision = Number(draft.baseRevision || 0);
      bsState.savedAt = draft.savedAt || null;
      bsState.saveStatus = 'error';
      bsState.saveError = error.message || 'Could not load saved session; local draft restored.';
      bsState.loaded = true;
      bsRenderStudio();
      if (bsState.points.length && !bsPolicyState().readOnly) bsRunAnalysis({ fromLoad: true });
      return;
    }
    bsState.loaded = true;
    bsState.saveStatus = 'error';
    bsState.saveError = error.message || 'Could not load the saved Bode Studio session.';
    bsRenderStudio();
    return;
  }
  if (seq !== bsState.loadSeq || key !== bsLabKey()) return;
  if (!forceServer && bsState.localMutationSeq !== mutationAtStart) {
    bsState.savedRevision = Number(response.revision || 0);
    bsState.savedAt = response.saved_at || null;
    bsState.loaded = true;
    return;
  }
  if (forceServer) {
    bsClearLocalDraft();
    bsApplyServerSession(response);
    bsSaveLocalDraft(false, bsState.savedRevision);
    bsRenderStudio();
    return;
  }
  const draft = bsReadLocalDraft();
  if (draft && draft.dirty) {
    const serverRevision = Number(response.revision || 0);
    const draftRevision = Number(draft.baseRevision || 0);
    if (serverRevision > draftRevision) {
      bsApplySnapshot(draft.snapshot, draft.experimental);
      bsState.savedRevision = draftRevision;
      bsState.savedAt = response.saved_at || null;
      bsState.saveStatus = 'conflict';
      bsState.conflict = {
        current_revision: serverRevision,
        current_state: response.state,
        current_saved_at: response.saved_at,
        detail: 'A newer revision was saved in another tab or device. Your local changes are preserved.',
      };
      bsState.theoryHidden = Boolean(response.theory_hidden || bsPolicyState().hidden);
      bsState.theoryMessage = response.theory_message || '';
      bsState.loaded = true;
      bsRenderStudio();
      if (bsState.points.length && !bsPolicyState().readOnly) bsRunAnalysis({ fromLoad: true });
      return;
    }
    bsApplyServerSession(response, { recoveredDraft: draft });
    bsRenderStudio();
    return;
  }
  bsApplyServerSession(response);
  bsSaveLocalDraft(false, bsState.savedRevision);
  bsRenderStudio();
}

async function bsRefreshRevisionOnly() {
  const key = bsLabKey();
  const seq = ++bsState.loadSeq;
  try {
    const response = await act('bode-load', { ...bsContextPayload() });
    if (key !== bsLabKey() || seq !== bsState.loadSeq) return;
    bsState.savedRevision = Number(response.revision || 0);
    bsState.savedAt = response.saved_at || null;
    bsState.theoryHidden = Boolean(response.theory_hidden || bsPolicyState().hidden);
    bsState.loaded = true;
    bsState.saveStatus = 'dirty';
    bsRefreshPersistenceUi();
  } catch (error) {
    bsState.loaded = true;
    bsState.saveStatus = 'dirty';
    bsRefreshPersistenceUi();
  }
}

function bsTouchDirty() {
  bsState.localMutationSeq += 1;
  if (bsState.saving) bsState.pendingSave = true;
  const policy = bsPolicyState();
  if (policy.readOnly) {
    bsState.saveStatus = 'saved';
    bsSaveLocalDraft(false, bsState.savedRevision);
    bsRefreshPersistenceUi();
    return;
  }
  bsSaveLocalDraft(true, bsState.savedRevision);
  bsState.saveStatus = bsState.conflict ? 'conflict' : 'dirty';
  bsRefreshPersistenceUi();
  bsScheduleAutosave();
}

function bsScheduleAutosave(delay = 900) {
  if (bsPolicyState().readOnly || bsState.conflict) return;
  if (bsState.autosaveTimer) clearTimeout(bsState.autosaveTimer);
  bsState.autosaveTimer = setTimeout(() => {
    bsState.autosaveTimer = null;
    bsSaveSession(false);
  }, delay);
}

async function bsSaveSession(manual = false) {
  if (bsPolicyState().readOnly) {
    bsState.saveStatus = 'saved';
    bsRefreshPersistenceUi();
    return;
  }
  if (bsState.conflict && !manual) return;
  if (bsState.saving) {
    bsState.pendingSave = true;
    return;
  }
  const key = bsLabKey();
  const sentFingerprint = bsStateFingerprint();
  bsState.saving = true;
  if (manual || bsState.saveStatus !== 'dirty') {
    bsState.saveStatus = 'saving';
    bsRefreshPersistenceUi();
  }
  let succeeded = false;
  try {
    const response = await act('bode-save', {
      state: bsBuildStateSnapshot(),
      expected_revision: bsState.savedRevision,
      ...bsContextPayload(),
    });
    if (key !== bsLabKey()) return;
    succeeded = true;
    bsState.savedRevision = Number(response.revision || bsState.savedRevision + 1);
    bsState.savedAt = response.saved_at || new Date().toISOString();
    bsState.conflict = null;
    bsState.saveError = '';
    if (response.state && response.state.experimental) {
      bsState.experimental = response.state.experimental;
      bsState.theoryHidden = Boolean(response.theory_hidden || bsState.theoryHidden);
    }
    if (bsStateFingerprint() === sentFingerprint) {
      bsState.saveStatus = 'saved';
      bsSaveLocalDraft(false, bsState.savedRevision);
    } else {
      bsState.saveStatus = 'dirty';
      bsSaveLocalDraft(true, bsState.savedRevision);
      bsScheduleAutosave(400);
    }
  } catch (error) {
    if (key !== bsLabKey()) return;
    if (error.status === 409) {
      bsState.saveStatus = 'conflict';
      bsState.saveError = error.message || 'Revision conflict.';
      bsSaveLocalDraft(true, bsState.savedRevision);
      let latest = null;
      try {
        latest = await act('bode-load', { ...bsContextPayload() });
      } catch (loadError) {
        latest = null;
      }
      if (key !== bsLabKey()) return;
      if (latest) {
        bsState.conflict = {
          current_revision: Number(latest.revision || 0),
          current_state: latest.state,
          current_saved_at: latest.saved_at,
          detail: error.message || 'Revision conflict. Local changes were kept.',
        };
      } else if (!bsState.conflict) {
        bsState.conflict = { current_revision: 0, current_state: null, detail: error.message };
      }
      bsRenderStudio();
    } else {
      bsState.saveStatus = 'error';
      bsState.saveError = error.message || 'Could not save the Bode Studio session.';
      bsSaveLocalDraft(true, bsState.savedRevision);
      bsRefreshPersistenceUi();
      if (manual) {
        // keep the state intact; the local draft is preserved for reload/retry
      }
    }
  } finally {
    if (key === bsLabKey()) {
      bsState.saving = false;
      if (!succeeded && bsState.saveStatus === 'saved') bsState.saveStatus = 'dirty';
      if (!bsState.conflict) bsRefreshPersistenceUi();
      if (bsState.pendingSave && !bsPolicyState().readOnly && !bsState.conflict) {
        bsState.pendingSave = false;
        bsScheduleAutosave(250);
      }
    }
  }
}

function bodeStudioSaveNow(btn) {
  if (btn && typeof setButtonBusy === 'function') {
    setButtonBusy(btn, true, 'Saving…');
    bsSaveSession(true).finally(() => setButtonBusy(btn, false));
  } else {
    bsSaveSession(true);
  }
}

function bodeStudioRetrySave(btn) {
  bsState.saveError = '';
  bodeStudioSaveNow(btn);
}

function bodeStudioReloadServer() {
  bsState.conflict = null;
  bsState.saveError = '';
  bsLoadSession({ forceServer: true });
}

function bodeStudioOverwriteConflict(btn) {
  if (!bsState.conflict) return;
  bsState.savedRevision = Number(bsState.conflict.current_revision || 0);
  bsState.conflict = null;
  bsState.saveError = '';
  bsState.lastExport = null;
  bodeStudioSaveNow(btn);
}

function bodeStudioNotes(value) {
  bsState.notes = value;
  bsTouchDirty();
}

function bodeStudioSelectFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  bsSetFiles(files);
}

function bodeStudioRemoveFile(id) {
  bsState.files = bsState.files.filter((entry) => entry.id !== id);
  bsState.dataset = null;
  bsState.inputChannel = '';
  bsState.outputChannel = '';
  bsState.points = [];
  bsState.errors = [];
  bsState.experimental = null;
  bsState.theory = null;
  bsState.comparison = null;
  bsState.theoryMessage = '';
  bsState.view = null;
  bsState.hoverLogF = null;
  bsState.analysisError = '';
  bsState.discoveryError = '';
  bsState.discoverySeq += 1;
  bsState.analysisSeq += 1;
  bsState.lastPlotData = null;
  bsState.channelMetadata = [];
  bsState.sourceFiles = bsState.files.map((entry) => ({
    name: entry.name,
    size: entry.size,
    type: entry.file?.type || '',
  }));
  if (bsState.files.length) bsDiscoverChannels();
  else {
    bsRenderStudio();
    bsTouchDirty();
  }
}

function bsSetFiles(files) {
  if (files.length > BS_MAX_FILES) {
    bsState.files = [];
    bsState.dataset = null;
    bsState.discoveryError = `Upload at most ${BS_MAX_FILES} CSV files per measurement sweep.`;
    bsState.points = [];
    bsState.experimental = null;
    bsState.theory = null;
    bsState.comparison = null;
    bsState.lastPlotData = null;
    bsRenderStudio();
    return;
  }
  bsState.files = files.map((file) => ({
    id: bsState.nextFileId++,
    name: file.name || 'measurement.csv',
    size: file.size || 0,
    file,
  }));
  bsState.dataset = null;
  bsState.discoveryError = '';
  bsState.inputChannel = '';
  bsState.outputChannel = '';
  bsState.points = [];
  bsState.errors = [];
  bsState.experimental = null;
  bsState.theory = null;
  bsState.comparison = null;
  bsState.theoryHidden = false;
  bsState.theoryMessage = '';
  bsState.analysisError = '';
  bsState.manualError = '';
  bsState.view = null;
  bsState.hoverLogF = null;
  bsState.lastPlotData = null;
  bsState.conflict = null;
  bsState.sourceFiles = bsState.files.map((entry) => ({
    name: entry.name,
    size: entry.size,
    type: entry.file?.type || '',
  }));
  bsState.channelMetadata = [];
  bsState.discoverySeq += 1;
  bsState.analysisSeq += 1;
  bsState.loaded = true;
  bsTouchDirty();
  bsDiscoverChannels();
}

async function bsDiscoverChannels() {
  if (!bsState.files.length) return;
  const seq = ++bsState.discoverySeq;
  bsState.discovering = true;
  bsState.discoveryError = '';
  bsState.dataset = null;
  bsRenderStudio();
  for (const entry of bsState.files) {
    try {
      const fd = formData(entry.file);
      const data = await act('scope-channels', fd);
      if (seq !== bsState.discoverySeq) return;
      bsState.dataset = { ...data, fileName: entry.name };
      bsState.channelMetadata = Array.isArray(data.channels) ? data.channels : [];
      bsState.discovering = false;
      if (!data.names.includes(bsState.inputChannel)) bsState.inputChannel = '';
      if (!data.names.includes(bsState.outputChannel)) bsState.outputChannel = '';
      bsTouchDirty();
      bsRenderStudio();
      return;
    } catch (error) {
      if (seq !== bsState.discoverySeq) return;
      bsState.discoveryError = error.message || 'Could not read the CSV channels.';
    }
  }
  bsState.discovering = false;
  bsRenderStudio();
}

function bodeStudioSetChannel(kind, value) {
  if (kind === 'input') bsState.inputChannel = value;
  else if (kind === 'output') bsState.outputChannel = value;
  bsRenderStudio();
  bsTouchDirty();
}

function bodeStudioDraft(key, value) {
  if (Object.prototype.hasOwnProperty.call(bsState.manualDraft, key)) bsState.manualDraft[key] = value;
}

function bodeStudioSetOption(key, value) {
  if (key === 'circuitType') bsState.circuitType = value;
  if (key === 'gainTolerance') {
    const number = Number(value);
    if (Number.isFinite(number) && number >= 0.01 && number <= 50) bsState.gainTolerance = number;
  }
  if (key === 'phaseTolerance') {
    const number = Number(value);
    if (Number.isFinite(number) && number >= 0.01 && number <= 180) bsState.phaseTolerance = number;
  }
  bsTouchDirty();
  if (bsState.points.length && bsState.experimental) bsRunAnalysis();
  else bsRenderStudio();
}

function bsPointUnreliable(point) {
  return point.reliable === false || point.anomalous === true || Number(point.confidence ?? 1) < BS_MIN_CONFIDENCE;
}

function bodeStudioAddPoint() {
  const draft = bsState.manualDraft;
  const frequency = Number(draft.frequency);
  const gain = Number(draft.gain);
  const phase = Number(draft.phase);
  const confidence = draft.confidence === '' ? 1 : Number(draft.confidence);
  if (!Number.isFinite(frequency) || frequency <= 0) {
    bsState.manualError = 'Enter a positive frequency in Hz.';
    bsRenderStudio();
    return;
  }
  if (!Number.isFinite(gain) || gain < -300 || gain > 300) {
    bsState.manualError = 'Enter a gain between -300 and 300 dB.';
    bsRenderStudio();
    return;
  }
  if (!Number.isFinite(phase) || Math.abs(phase) > 3600) {
    bsState.manualError = 'Enter a finite phase in degrees (within ±3600°).';
    bsRenderStudio();
    return;
  }
  if (!Number.isFinite(confidence) || confidence < 0 || confidence > 1) {
    bsState.manualError = 'Enter a confidence between 0 and 1.';
    bsRenderStudio();
    return;
  }
  bsState.manualError = '';
  bsState.points.push({
    id: bsState.nextPointId++,
    frequency_hz: frequency,
    gain_db: gain,
    phase_deg: phase,
    confidence,
    reliable: true,
    warnings: [],
    source: 'Manual entry',
    manual: true,
  });
  bsState.manualDraft = { frequency: '', gain: '', phase: '', confidence: '1' };
  bsTouchDirty();
  bsRenderStudio();
  bsRunAnalysis();
}

function bsPointPayload(point) {
  const payload = {
    frequency_hz: Number(point.frequency_hz),
    gain_db: Number(point.gain_db),
    phase_deg: Number(point.phase_deg),
    confidence: Number(point.confidence ?? 1),
    reliable: point.reliable !== false,
    warnings: Array.isArray(point.warnings) ? point.warnings.slice(0, 8) : [],
  };
  if (point.source) payload.source = String(point.source).slice(0, 160);
  if (point.input_channel) payload.input_channel = String(point.input_channel).slice(0, 80);
  if (point.output_channel) payload.output_channel = String(point.output_channel).slice(0, 80);
  if (point.measured_frequency_hz != null && Number.isFinite(Number(point.measured_frequency_hz))) {
    payload.measured_frequency_hz = Number(point.measured_frequency_hz);
  }
  return payload;
}

function bodeStudioRemovePoint(id) {
  bsState.points = bsState.points.filter((point) => String(point.id) !== String(id));
  bsState.analysisSeq += 1;
  if (!bsState.points.length) {
    bsState.analyzing = false;
    bsState.experimental = null;
    bsState.theory = null;
    bsState.comparison = null;
    bsState.theoryMessage = '';
    bsState.analysisError = '';
    bsState.view = null;
    bsState.hoverLogF = null;
    bsState.lastPlotData = null;
    bsTouchDirty();
    bsRenderStudio();
    return;
  }
  bsState.view = null;
  bsState.hoverLogF = null;
  bsRenderStudio();
  bsTouchDirty();
  bsRunAnalysis();
}

function bodeStudioRemoveUnreliable() {
  if (!bsState.points.some(bsPointUnreliable)) return;
  bsState.points = bsState.points.filter((point) => !bsPointUnreliable(point));
  bsState.analysisSeq += 1;
  if (!bsState.points.length) {
    bsState.analyzing = false;
    bsState.experimental = null;
    bsState.theory = null;
    bsState.comparison = null;
    bsState.analysisError = '';
    bsState.view = null;
    bsState.hoverLogF = null;
    bsState.lastPlotData = null;
    bsTouchDirty();
    bsRenderStudio();
    return;
  }
  bsState.view = null;
  bsState.hoverLogF = null;
  bsRenderStudio();
  bsTouchDirty();
  bsRunAnalysis();
}

function bodeStudioClearPoints() {
  bsState.points = [];
  bsState.analysisSeq += 1;
  bsState.analyzing = false;
  bsState.experimental = null;
  bsState.theory = null;
  bsState.comparison = null;
  bsState.theoryMessage = '';
  bsState.analysisError = '';
  bsState.errors = [];
  bsState.view = null;
  bsState.hoverLogF = null;
  bsState.lastPlotData = null;
  bsTouchDirty();
  bsRenderStudio();
}

async function bodeStudioAnalyze() {
  if (!bsState.points.length) {
    bsState.analysisError = 'Add at least one measurement point before running the analysis.';
    bsRenderStudio();
    return;
  }
  await bsRunAnalysis();
}

async function bodeStudioAnalyzeFiles() {
  if (bsState.busySweep) return;
  if (!bsState.files.length) {
    bsState.discoveryError = 'Select one or more CSV files first.';
    bsRenderStudio();
    return;
  }
  if (!bsState.inputChannel || !bsState.outputChannel) {
    bsState.discoveryError = 'Select both input and output channels explicitly.';
    bsRenderStudio();
    return;
  }
  if (bsState.inputChannel === bsState.outputChannel) {
    bsState.discoveryError = 'Input and output channels must be different.';
    bsRenderStudio();
    return;
  }
  const seq = ++bsState.sweepSeq;
  bsState.analysisSeq += 1;
  bsState.busySweep = true;
  bsState.analysisError = '';
  bsState.discoveryError = '';
  bsState.hoverLogF = null;
  bsRenderStudio();
  const fd = new FormData();
  bsState.files.forEach((entry) => fd.append('files', entry.file, entry.name));
  fd.append('input_channel', bsState.inputChannel);
  fd.append('output_channel', bsState.outputChannel);
  fd.append('circuit_type', bsState.circuitType);
  fd.append('gain_tolerance_db', String(bsState.gainTolerance));
  fd.append('phase_tolerance_deg', String(bsState.phaseTolerance));
  try {
    const data = await act('bode-sweep', fd);
    if (seq !== bsState.sweepSeq) return;
    const points = Array.isArray(data.points) ? data.points : [];
    bsState.points = points.map((point) => ({
      ...point,
      id: bsState.nextPointId++,
      source: point.source || 'CSV measurement',
      manual: false,
    }));
    bsState.errors = Array.isArray(data.errors) ? data.errors : [];
    bsState.experimental = data.experimental || null;
    bsState.theory = data.theory || null;
    bsState.comparison = data.comparison || null;
    bsState.theoryHidden = Boolean(data.theory_hidden);
    bsState.theoryMessage = data.theory_message || '';
    bsState.analysisError = '';
    bsState.view = null;
    bsState.hoverLogF = null;
    bsState.conflict = null;
    bsTouchDirty();
  } catch (error) {
    if (seq !== bsState.sweepSeq) return;
    bsState.analysisError = error.message || 'CSV analysis failed.';
  } finally {
    if (seq === bsState.sweepSeq) {
      bsState.busySweep = false;
      bsRenderStudio();
    }
  }
}

async function bsRunAnalysis(options = {}) {
  const fromLoad = Boolean(options.fromLoad);
  if (!bsState.points.length) return;
  const seq = ++bsState.analysisSeq;
  bsState.analyzing = true;
  bsState.analysisError = '';
  if (!fromLoad) bsRenderStudio();
  const payload = {
    points: bsState.points.map(bsPointPayload),
    circuit_type: bsState.circuitType,
    duplicate_tolerance: 0.001,
    min_confidence: BS_MIN_CONFIDENCE,
    gain_tolerance_db: bsState.gainTolerance,
    phase_tolerance_deg: bsState.phaseTolerance,
    validated_loop_gain: Boolean(bsState.validatedLoopGain),
  };
  try {
    const data = await act('bode-compare', payload);
    if (seq !== bsState.analysisSeq) return;
    bsState.experimental = data.experimental || null;
    bsState.theory = data.theory || null;
    bsState.comparison = data.comparison || null;
    bsState.theoryHidden = Boolean(data.theory_hidden);
    bsState.theoryMessage = data.theory_message || '';
    bsState.analysisError = '';
    bsState.view = null;
    bsState.hoverLogF = null;
  } catch (error) {
    if (seq !== bsState.analysisSeq) return;
    bsState.analysisError = error.message || 'Bode analysis failed.';
    bsState.experimental = null;
    bsState.theory = null;
    bsState.comparison = null;
  } finally {
    if (seq === bsState.analysisSeq) {
      bsState.analyzing = false;
      bsRenderStudio();
    }
  }
}

function bsTimeSeconds(value) {
  if (value == null || value === '') return '—';
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  const abs = Math.abs(number);
  if (abs >= 1) return `${bsNum(number, 4)} s`;
  if (abs >= 1e-3) return `${bsNum(number * 1e3, 4)} ms`;
  if (abs >= 1e-6) return `${bsNum(number * 1e6, 4)} µs`;
  if (abs >= 1e-9) return `${bsNum(number * 1e9, 4)} ns`;
  return `${number.toExponential(3)} s`;
}

function bsUncertaintyText(uncertainty) {
  if (!uncertainty || !uncertainty.available) return 'Not available';
  const parts = [];
  if (uncertainty.cutoff_uncertainty_hz != null) {
    parts.push(`fc ± ${bsFreq(uncertainty.cutoff_uncertainty_hz)}`);
  }
  if (uncertainty.cutoff_relative_uncertainty_percent != null) {
    parts.push(`±${bsNum(uncertainty.cutoff_relative_uncertainty_percent, 2)}%`);
  }
  if (uncertainty.gain_standard_uncertainty_db != null) {
    parts.push(`gain σ ${bsNum(uncertainty.gain_standard_uncertainty_db, 2)} dB`);
  }
  if (uncertainty.phase_standard_uncertainty_deg != null) {
    parts.push(`phase σ ${bsNum(uncertainty.phase_standard_uncertainty_deg, 2)}°`);
  }
  return parts.join(' · ') || 'Estimated from spacing';
}

function bsPersistenceStatusHtml() {
  const policy = bsPolicyState();
  if (policy.readOnly) {
    return bsNotice('warn', '<b>Exam submitted.</b> The saved session is read-only. Reports remain available; theory comparison stays hidden unless released.');
  }
  if (bsState.saveStatus === 'loading') {
    return bsNotice('info', '<span class="spinner" aria-hidden="true"></span> Loading saved Bode Studio session…');
  }
  if (bsState.conflict) {
    const current = bsState.conflict.current_revision ?? '—';
    return bsNotice(
      'error',
      `<b>Revision conflict.</b> ${bsEsc(bsState.conflict.detail || 'Another tab or device saved a newer revision.')} Server revision: ${bsEsc(String(current))}. Your local edits are preserved.` +
        `<div class="bode-action-row"><button type="button" class="small" onclick="bodeStudioReloadServer()">Reload latest server version</button>` +
        `<button type="button" class="alt small" onclick="bodeStudioOverwriteConflict(this)">Keep my edits &amp; save new revision</button></div>`
    );
  }
  if (bsState.saveStatus === 'error') {
    return bsNotice(
      'warn',
      `<b>Save failed.</b> ${bsEsc(bsState.saveError || 'The server could not be reached.')} Your measurements, notes and tolerances are kept locally and in this page.` +
        `<div class="bode-action-row"><button type="button" class="small" onclick="bodeStudioRetrySave(this)">Retry save</button></div>`
    );
  }
  if (bsState.saveStatus === 'saving') {
    return bsNotice('info', '<span class="spinner" aria-hidden="true"></span> Saving session…');
  }
  if (bsState.saveStatus === 'dirty') {
    return bsNotice('info', `Unsaved changes — autosave pending. Saved revision: ${bsState.savedRevision || 0}.`);
  }
  if (bsState.saveStatus === 'saved') {
    const savedTime = bsState.savedAt ? new Date(bsState.savedAt).toLocaleString() : '—';
    if (!bsState.savedRevision) {
      return bsNotice('info', 'New session — changes autosave as you work. Raw CSV files are not stored.');
    }
    return bsNotice('info', `Saved · revision ${bsState.savedRevision || 0} · ${bsEsc(savedTime)}. Raw CSV files are not stored.`);
  }
  return '';
}

function bsPersistencePanelHtml() {
  const policy = bsPolicyState();
  const savedChannels = (bsState.inputChannel || bsState.outputChannel)
    ? `<div class="bode-channel-meta"><span class="bode-chip"><strong>Saved selection</strong> · ${bsEsc(bsState.inputChannel || '—')} → ${bsEsc(bsState.outputChannel || '—')}</span>${(bsState.channelMetadata || []).map((channel) => `<span class="bode-chip">${bsEsc(channel.name || '')}${channel.samples != null ? ` · ${bsEsc(String(channel.samples))} samples` : ''}${channel.time_unit || channel.voltage_unit ? ` · ${bsEsc(channel.time_unit || '')} / ${bsEsc(channel.voltage_unit || '')}` : ''}</span>`).join('')}</div>`
    : '';
  const sources = bsState.sourceFiles?.length
    ? `<p class="sm">Saved source metadata (no raw CSV): ${bsEsc(bsState.sourceFiles.map((entry) => entry.name).join(', '))}</p>`
    : '';
  return `<div class="bode-panel bode-session-panel" id="bode-session-panel">
    <div class="bode-panel-title"><h3>Saved session &amp; engineering report</h3><span class="bode-badge neutral" id="bode-revision-badge">Revision ${bsState.savedRevision || 0}</span></div>
    <div id="bode-persistence-panel">${bsPersistenceStatusHtml()}</div>
    ${savedChannels}${sources}
    <label>Student notes (saved with the session and included in reports)
      <textarea id="bode-notes" rows="4" maxlength="5000" placeholder="Record observations, setup details and error analysis…" ${policy.readOnly ? 'disabled' : ''} oninput="bodeStudioNotes(this.value)">${bsEsc(bsState.notes || '')}</textarea>
    </label>
    <div class="bode-action-row">
      ${policy.readOnly ? '' : '<button type="button" class="small" onclick="bodeStudioSaveNow(this)">Save now</button>'}
      <button type="button" class="alt small" onclick="bodeStudioExportReport('csv',this)">Export CSV</button>
      <button type="button" class="alt small" onclick="bodeStudioExportReport('json',this)">Export JSON</button>
      <button type="button" class="alt small" onclick="bodeStudioExportReport('html',this)">Print HTML</button>
      <button type="button" class="alt small" onclick="bodeStudioExportReport('pdf',this)">Export PDF</button>
    </div>
  </div>`;
}

function bsRefreshPersistenceUi() {
  const panel = $('bode-persistence-panel');
  if (panel) panel.innerHTML = bsPersistenceStatusHtml();
  const badge = $('bode-revision-badge');
  if (badge) badge.textContent = `Revision ${bsState.savedRevision || 0}`;
}

async function bodeStudioExportReport(format, btn) {
  if (btn && typeof setButtonBusy === 'function') setButtonBusy(btn, true, 'Preparing…');
  try {
    const blob = await act(
      'bode-report',
      {
        format,
        state: bsBuildStateSnapshot(),
        ...bsContextPayload(),
      },
      true
    );
    bsState.lastExport = { format, type: blob.type, size: blob.size };
    if (format === 'html') {
      const url = URL.createObjectURL(blob);
      const view = window.open(url, '_blank');
      if (view) {
        setTimeout(() => {
          try {
            view.focus();
            view.print();
          } catch (error) {
            // User can use the Print button inside the report page.
          }
          setTimeout(() => URL.revokeObjectURL(url), 60000);
        }, 500);
      } else {
        bsDownloadBlob(blob, 'ScopeSense-Bode-Report.html');
        setTimeout(() => URL.revokeObjectURL(url), 5000);
      }
    } else {
      const extension = { csv: 'csv', json: 'json', pdf: 'pdf' }[format] || format;
      bsDownloadBlob(blob, `ScopeSense-Bode-Report.${extension}`);
    }
    if (typeof toast === 'function') toast(`Engineering report exported as ${String(format).toUpperCase()}.`);
  } catch (error) {
    if (typeof toast === 'function') toast(error.message || 'Report export failed.');
    else throw error;
  } finally {
    if (btn && typeof setButtonBusy === 'function') setButtonBusy(btn, false);
  }
}

function bodeStudioUseSuggestion(frequency) {
  bsState.manualDraft.frequency = String(Number(Number(frequency).toPrecision(8)));
  bsRenderStudio();
  const input = $('bode-manual-freq');
  if (input) {
    input.focus();
    input.select();
  }
}

function bsNotice(type, html) {
  return `<div class="bode-notice ${type}">${html}</div>`;
}

function bsMetric(label, value, note = '', muted = false) {
  return `<div class="bode-metric${muted ? ' muted' : ''}"><small>${bsEsc(label)}</small><b>${bsEsc(value)}</b>${note ? `<span>${bsEsc(note)}</span>` : ''}</div>`;
}

function bsDashboardHtml() {
  if (bsState.analyzing) return bsNotice('info', '<span class="spinner" aria-hidden="true"></span> Analyzing Bode data…');
  const exp = bsState.experimental;
  if (!exp) {
    if (!bsState.points.length) return bsNotice('info', 'Upload CSV measurements or add a manual point to start the experimental analysis.');
    return '';
  }
  const policy = bsPolicyState();
  const hidden = bsState.theoryHidden || policy.hidden;
  const theory = (!hidden && bsState.theory && bsState.theory.available) ? bsState.theory : null;
  const comparison = !hidden ? bsState.comparison : null;
  const theoryValue = (value, formatter) => {
    if (hidden) return 'Hidden in Exam mode';
    if (!theory) return 'Not available';
    return value == null ? 'Not estimated' : formatter(value);
  };
  const theoryCutoff = theoryValue(theory?.cutoff_frequency_hz, bsFreq);
  const theoryNote = hidden
    ? 'Theory comparison is available in Practice mode or after release.'
    : theory
      ? [
          theory.circuit_type || '',
          theory.lower_cutoff_hz != null && theory.upper_cutoff_hz != null
            ? `Lower ${bsFreq(theory.lower_cutoff_hz)} · Upper ${bsFreq(theory.upper_cutoff_hz)}` : '',
        ].filter(Boolean).join(' · ')
      : (bsState.theoryMessage || 'No approved AC simulation.');
  const expCutoff = exp.cutoff_frequency_hz != null ? bsFreq(exp.cutoff_frequency_hz) : 'Not estimated';
  const expCutoffNote = exp.lower_cutoff_hz != null && exp.upper_cutoff_hz != null
    ? `Lower ${bsFreq(exp.lower_cutoff_hz)} · Upper ${bsFreq(exp.upper_cutoff_hz)}`
    : exp.circuit_type === 'highpass'
      ? 'High-pass bandwidth extends to infinite frequency'
      : (exp.cutoff_frequency_hz == null ? 'Insufficient measurements for a bracketed -3 dB crossing' : '');
  const deviation = comparison && comparison.cutoff_deviation_percent != null
    ? `${bsNum(comparison.cutoff_deviation_percent, 2)} %`
    : hidden ? 'Hidden in Exam mode' : '—';
  const deviationNote = comparison && comparison.cutoff_deviation_hz != null
    ? `Δf = ${bsNum(comparison.cutoff_deviation_hz, 3)} Hz`
    : '';
  const passband = exp.passband_gain_db != null ? `${bsNum(exp.passband_gain_db, 2)} dB` : 'Not estimated';
  const passbandNote = !hidden && theory && theory.passband_gain_db != null
    ? `Theory: ${bsNum(theory.passband_gain_db, 2)} dB` : '';
  const bandwidth = exp.bandwidth_hz != null ? bsFreq(exp.bandwidth_hz) : 'Not estimated';
  const bandwidthNote = !hidden && theory && theory.bandwidth_hz != null
    ? `Theory: ${bsFreq(theory.bandwidth_hz)}`
    : (exp.circuit_type === 'highpass' && exp.cutoff_frequency_hz != null ? 'Unbounded above' : '');
  const rolloff = exp.rolloff_db_per_decade != null ? `${bsNum(exp.rolloff_db_per_decade, 2)} dB/dec` : 'Not estimated';
  const rolloffNote = exp.circuit_type === 'bandpass'
    ? [exp.low_frequency_rolloff_db_per_decade != null ? `Low ${bsNum(exp.low_frequency_rolloff_db_per_decade, 2)}` : '', exp.high_frequency_rolloff_db_per_decade != null ? `High ${bsNum(exp.high_frequency_rolloff_db_per_decade, 2)}` : ''].filter(Boolean).join(' · ')
    : (!hidden && theory && theory.rolloff_db_per_decade != null ? `Theory: ${bsNum(theory.rolloff_db_per_decade, 2)} dB/dec` : '');
  const gainMae = comparison && comparison.gain_mae_db != null
    ? `${bsNum(comparison.gain_mae_db, 3)} / ${bsNum(comparison.gain_rmse_db, 3)} dB`
    : hidden ? 'Hidden in Exam mode' : '—';
  const phaseMae = comparison && comparison.phase_mae_deg != null
    ? `${bsNum(comparison.phase_mae_deg, 3)} / ${bsNum(comparison.phase_rmse_deg, 3)} °`
    : hidden ? 'Hidden in Exam mode' : '—';
  const confidence = exp.confidence != null
    ? `${Math.round(Number(exp.confidence) * 100)}%${exp.confidence_label ? ` (${exp.confidence_label})` : ''}`
    : '—';
  const confidenceNote = `${exp.reliable_point_count ?? 0} / ${exp.point_count ?? 0} reliable points`;
  const resonanceFrequency = exp.circuit_type === 'bandstop' ? exp.notch_frequency_hz : exp.resonant_frequency_hz;
  const resonanceLabel = exp.circuit_type === 'bandstop' ? 'Notch frequency' : 'Resonant frequency';
  const resonanceValue = resonanceFrequency != null ? bsFreq(resonanceFrequency) : 'Not estimated';
  const resonanceNote = exp.quality_factor_q != null ? `Q = ${bsNum(exp.quality_factor_q, 3)}` : (exp.resonance?.reason || '');
  const qValue = exp.quality_factor_q != null ? bsNum(exp.quality_factor_q, 3) : 'Not estimated';
  const rippleValue = exp.passband_ripple_db != null ? `${bsNum(exp.passband_ripple_db, 3)} dB` : 'Not estimated';
  const stopAttValue = exp.stopband_attenuation_db != null ? `${bsNum(exp.stopband_attenuation_db, 2)} dB` : 'Not estimated';
  const stopAttNote = exp.stopband_max_attenuation_db != null ? `Max ${bsNum(exp.stopband_max_attenuation_db, 2)} dB` : '';
  const groupDelayValue = exp.group_delay_s != null ? bsTimeSeconds(exp.group_delay_s) : 'Not estimated';
  const slopeValue = exp.gain_slope_db_per_decade != null ? `${bsNum(exp.gain_slope_db_per_decade, 2)} dB/dec` : 'Not estimated';
  const slopeNote = exp.gain_slope_db_per_octave != null ? `${bsNum(exp.gain_slope_db_per_octave, 2)} dB/oct` : '';
  const orderValue = exp.filter_order_estimate != null
    ? `${bsNum(exp.filter_order_estimate, 2)}${exp.filter_order?.filter_order_rounded != null ? ` (~${exp.filter_order.filter_order_rounded})` : ''}`
    : 'Not estimated';
  const orderNote = exp.filter_order?.reason || '';
  const uncertaintyValue = bsUncertaintyText(exp.measurement_uncertainty);
  const uncertaintyNote = exp.measurement_uncertainty?.available
    ? 'Robust noise + -3 dB bracket width'
    : (exp.measurement_uncertainty?.reason || '');
  const marginsReady = exp.validated_loop_gain && (exp.phase_margin_deg != null || exp.gain_margin_db != null);
  const marginValue = marginsReady
    ? [
        exp.phase_margin_deg != null ? `PM ${bsNum(exp.phase_margin_deg, 2)}°` : '',
        exp.gain_margin_db != null ? `GM ${bsNum(exp.gain_margin_db, 2)} dB` : '',
      ].filter(Boolean).join(' · ')
    : 'Not computed';
  const marginNote = exp.validated_loop_gain
    ? (exp.loop_margins?.reason || '')
    : 'Requires validated loop-gain data';
  const anomalyCount = Number(exp.anomalous_point_count || (exp.anomalies || []).length || 0);
  const items = [
    bsMetric('Theoretical cutoff', theoryCutoff, theoryNote, hidden || !theory),
    bsMetric('Experimental cutoff', expCutoff, expCutoffNote, exp.cutoff_frequency_hz == null),
    bsMetric('Cutoff deviation', deviation, deviationNote, hidden || !comparison || comparison.cutoff_deviation_percent == null),
    bsMetric('Passband gain', passband, passbandNote, exp.passband_gain_db == null),
    bsMetric('Bandwidth', bandwidth, bandwidthNote, exp.bandwidth_hz == null),
    bsMetric('Roll-off', rolloff, rolloffNote, exp.rolloff_db_per_decade == null),
    bsMetric('Gain MAE / RMSE', gainMae, hidden ? '' : 'Mean absolute / root mean square error', hidden || !comparison || comparison.gain_mae_db == null),
    bsMetric('Phase MAE / RMSE', phaseMae, hidden ? '' : 'Mean absolute / root mean square error', hidden || !comparison || comparison.phase_mae_deg == null),
    bsMetric('Measurement confidence', confidence, confidenceNote, exp.confidence == null),
    bsMetric(resonanceLabel, resonanceValue, resonanceNote, resonanceFrequency == null),
    bsMetric('Quality factor Q', qValue, exp.resonance?.reason || '', exp.quality_factor_q == null),
    bsMetric('Passband ripple', rippleValue, exp.passband_ripple?.reason || '', exp.passband_ripple_db == null),
    bsMetric('Stopband attenuation', stopAttValue, stopAttNote || exp.stopband_attenuation?.reason || '', exp.stopband_attenuation_db == null),
    bsMetric('Group delay', groupDelayValue, exp.group_delay?.reason || '', exp.group_delay_s == null),
    bsMetric('Gain slope', slopeValue, slopeNote || exp.gain_slope?.reason || '', exp.gain_slope_db_per_decade == null),
    bsMetric('Filter order estimate', orderValue, orderNote, exp.filter_order_estimate == null),
    bsMetric('Measurement uncertainty', uncertaintyValue, uncertaintyNote, !exp.measurement_uncertainty?.available),
    bsMetric('Phase / gain margin', marginValue, marginNote, !marginsReady),
    bsMetric('Anomalous points', String(anomalyCount), anomalyCount ? 'Excluded from feature fits; recheck these frequencies.' : 'No anomalies detected', false),
  ];
  let html = `<div class="bode-metrics-grid">${items.join('')}</div>`;

  if (hidden) {
    html += bsNotice('warn', `<b>Theory comparison is hidden in Exam mode.</b> ${bsEsc(bsState.theoryMessage || 'Experimental measurements remain available; theoretical values will appear after your instructor releases results.')}`);
  } else if (bsState.theoryMessage) {
    html += bsNotice('warn', bsEsc(bsState.theoryMessage));
  }
  if (exp.warnings && exp.warnings.length) {
    html += bsNotice('warn', `<b>Measurement notes</b><ul>${exp.warnings.map((warning) => `<li>${bsEsc(warning)}</li>`).join('')}</ul>`);
  }
  if (exp.required_measurements && exp.required_measurements.length) {
    html += bsNotice('warn', `<b>Additional measurements recommended</b><ul>${exp.required_measurements.map((item) => `<li>${bsEsc(item)}</li>`).join('')}</ul>`);
  }
  if (comparison) {
    const tolerance = comparison.measurement_tolerance || {};
    const toleranceText = tolerance.usable_points
      ? `${tolerance.both_inside} / ${tolerance.usable_points} reliable in-range points inside gain ±${bsNum(tolerance.gain_tolerance_db, 3)} dB and phase ±${bsNum(tolerance.phase_tolerance_deg, 3)}° tolerances.`
      : 'No reliable measurement points lie inside the simulated frequency range.';
    const status = comparison.overall_status === 'pass' ? 'inside' : comparison.overall_status === 'fail' ? 'warn' : 'warn';
    html += bsNotice(status, `<b>Theory comparison: ${bsEsc(String(comparison.overall_status || '').toUpperCase())}</b><br>${bsEsc(toleranceText)}${comparison.unreliable_points?.length ? `<br>${comparison.unreliable_points.length} unreliable point(s) flagged and excluded from comparison metrics.` : ''}${comparison.out_of_range_points?.length ? `<br>${comparison.out_of_range_points.length} point(s) outside the simulated range (no extrapolation).` : ''}`);
    const engineeringDeviations = comparison.engineering_deviations || {};
    const deviationKeys = Object.keys(engineeringDeviations);
    if (deviationKeys.length) {
      html += `<details class="bode-engineering-deviations"><summary>Theoretical deviations for engineering metrics</summary><ul>${deviationKeys.map((key) => {
        const entry = engineeringDeviations[key] || {};
        const percent = entry.deviation_percent != null ? ` (${bsNum(entry.deviation_percent, 2)}%)` : '';
        return `<li>${bsEsc(key)}: measured ${bsEsc(bsNum(entry.measured, 4))}, theoretical ${bsEsc(bsNum(entry.theoretical, 4))}, deviation ${bsEsc(bsNum(entry.deviation, 4))}${bsEsc(percent)}</li>`;
      }).join('')}</ul></details>`;
    }
  }
  const suggestions = Array.isArray(exp.next_measurement_suggestions) ? exp.next_measurement_suggestions : [];
  if (suggestions.length) {
    html += bsNotice('info', `<b>Intelligent next measurement suggestions</b><ul>${suggestions.map((item) => {
      const priority = String(item.priority || 'medium').toUpperCase();
      const freq = Number(item.frequency_hz);
      return `<li><b>${bsEsc(priority)}</b> · ${bsEsc(bsFreq(freq))} — ${bsEsc(item.reason || '')} <small>(${bsEsc(item.basis || 'experimental_data')})</small> ${Number.isFinite(freq) ? `<button type="button" class="text small" onclick="bodeStudioUseSuggestion(${freq})">Use frequency</button>` : ''}</li>`;
    }).join('')}</ul>`);
  }
  return html;
}

function bsPlotShellHtml() {
  return `<div class="bode-plot-shell" id="bode-plot-shell">
    <div class="bode-plot-toolbar">
      <h3>Frequency response</h3>
      <div class="bode-plot-toolbar-actions">
        <button type="button" class="bode-plot-btn" onclick="bodeStudioZoom(0.7)" title="Zoom in">Zoom +</button>
        <button type="button" class="bode-plot-btn" onclick="bodeStudioZoom(1.4)" title="Zoom out">Zoom −</button>
        <button type="button" class="bode-plot-btn" onclick="bodeStudioResetZoom()" title="Reset zoom">Reset</button>
        <button type="button" class="bode-plot-btn" onclick="bodeStudioExportPng()">PNG</button>
        <button type="button" class="bode-plot-btn" onclick="bodeStudioExportSvg()">SVG</button>
      </div>
    </div>
    <div class="bode-plot-legend">
      <span class="bode-legend-item"><i class="bode-legend-line"></i>Experimental</span>
      <span class="bode-legend-item"><i class="bode-legend-line theory"></i>Theory (approved simulation)</span>
      <span class="bode-legend-item"><i class="bode-legend-dot bad"></i>Unreliable point</span>
      <span class="bode-legend-item"><i class="bode-legend-line ref"></i>−3 dB reference</span>
      <span class="bode-legend-item"><span class="bode-chip" style="background:#164259;color:#9fe8dc">Cutoff markers</span></span>
    </div>
    <div class="bode-plot-grid">
      <div class="bode-plot-card">
        <div class="bode-plot-card-head"><b>Magnitude vs Frequency</b><span>Gain (dB) · logarithmic frequency</span></div>
        <div class="bode-plot-wrap"><canvas id="bode-mag-canvas" class="bode-canvas" aria-label="Experimental and theoretical Bode magnitude plot"></canvas><div class="bode-tooltip" id="bode-mag-tooltip"></div></div>
      </div>
      <div class="bode-plot-card">
        <div class="bode-plot-card-head"><b>Phase vs Frequency</b><span>Phase (°) · unwrapped</span></div>
        <div class="bode-plot-wrap"><canvas id="bode-phase-canvas" class="bode-canvas" aria-label="Experimental and theoretical Bode phase plot"></canvas><div class="bode-tooltip" id="bode-phase-tooltip"></div></div>
      </div>
    </div>
  </div>`;
}

function bsPointsTableHtml() {
  if (!bsState.points.length) return '<p class="sm">No measurement points yet. Upload CSV captures or add a manual frequency, gain and phase point.</p>';
  const sorted = bsState.points.slice().sort((a, b) => Number(a.frequency_hz) - Number(b.frequency_hz));
  const unreliableCount = bsState.points.filter(bsPointUnreliable).length;
  const rows = sorted.map((point) => {
    const unreliable = bsPointUnreliable(point);
    const warningText = Array.isArray(point.warnings) && point.warnings.length ? `<small>${bsEsc(point.warnings[0])}${point.warnings.length > 1 ? ' …' : ''}</small>` : '';
    const measured = point.measured_frequency_hz != null && Number.isFinite(Number(point.measured_frequency_hz)) && Math.abs(Number(point.measured_frequency_hz) - Number(point.frequency_hz)) > Math.max(0.01, Number(point.frequency_hz) * 1e-4)
      ? `<small>measured ${bsFreq(point.measured_frequency_hz)}</small>` : '';
    const source = point.source || (point.manual ? 'Manual entry' : 'CSV measurement');
    return `<tr>
      <td class="num">${bsEsc(bsFreq(point.frequency_hz))}${measured}</td>
      <td class="num">${bsEsc(bsNum(point.gain_db, 4))} dB</td>
      <td class="num">${bsEsc(bsNum(point.phase_deg, 3))}°</td>
      <td class="num">${Math.round(Number(point.confidence ?? 1) * 100)}%</td>
      <td>${bsEsc(source)}</td>
      <td>${point.anomalous ? '<span class="bode-badge bad">Anomaly</span>' : (unreliable ? '<span class="bode-badge bad">Unreliable</span>' : '<span class="bode-badge ok">Reliable</span>')}${warningText}</td>
      <td class="bode-actions-cell"><button type="button" class="text small" onclick="bodeStudioRemovePoint('${bsEsc(point.id)}')">Remove</button></td>
    </tr>`;
  }).join('');
  return `<div class="bode-table-wrap">
    <table class="bode-table">
      <thead><tr><th>Frequency</th><th>Gain</th><th>Phase</th><th>Confidence</th><th>Source</th><th>Status</th><th></th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
  </div>
  <div class="bode-action-row">
    <button type="button" class="small" onclick="bodeStudioAnalyze(this)" ${bsState.analyzing || bsState.busySweep ? 'disabled' : ''}>${bsState.analyzing ? 'Analyzing…' : 'Analyze & Compare'}</button>
    ${unreliableCount ? `<button type="button" class="alt small" onclick="bodeStudioRemoveUnreliable()">Remove unreliable (${unreliableCount})</button>` : ''}
    <button type="button" class="alt small" onclick="bodeStudioClearPoints()">Clear points</button>
  </div>`;
}

function bsBodyHtml() {
  const policy = bsPolicyState();
  const chips = (bsState.dataset?.channels || []).map((channel) => `<span class="bode-chip"><strong>${bsEsc(channel.name)}</strong> · ${channel.samples} samples · ${bsEsc(channel.time_unit)} / ${bsEsc(channel.voltage_unit)}</span>`).join('');
  const filesHtml = bsState.files.length
    ? `<div class="bode-file-list">${bsState.files.map((entry) => `<div class="bode-file-item"><span><b>${bsEsc(entry.name)}</b> · ${bsBytes(entry.size)}</span><button type="button" class="text small" onclick="bodeStudioRemoveFile(${entry.id})">Remove</button></div>`).join('')}</div>`
    : '';
  let uploadPanel;
  if (!policy.allowCsv) {
    uploadPanel = `<div class="bode-panel" id="bode-upload-panel">
      <div class="bode-panel-title"><h3>CSV measurements</h3><span class="bode-badge warn">Exam policy</span></div>
      ${bsNotice('warn', 'Automatic CSV measurement analysis is disabled in this Exam. Enter measured frequency, gain and phase points manually below; theory comparison remains hidden until results are released.')}
    </div>`;
  } else {
    const names = bsState.dataset?.names || [];
    const inputOptions = ['<option value="">Select input channel</option>', ...names.map((name) => `<option value="${bsEsc(name)}" ${name === bsState.inputChannel ? 'selected' : ''}>${bsEsc(name)}</option>`)].join('');
    const outputOptions = ['<option value="">Select output channel</option>', ...names.map((name) => `<option value="${bsEsc(name)}" ${name === bsState.outputChannel ? 'selected' : ''}>${bsEsc(name)}</option>`)].join('');
    let discoveryHtml = '';
    if (bsState.discovering) discoveryHtml = `<div class="bode-notice info"><span class="spinner" aria-hidden="true"></span> Reading channel headers…</div>`;
    else if (bsState.discoveryError) discoveryHtml = bsNotice('error', bsEsc(bsState.discoveryError));
    if (bsState.dataset) {
      discoveryHtml += `<div class="bode-panel-title" style="margin-top:12px"><h3>Detected channels in ${bsEsc(bsState.dataset.fileName || bsState.files[0]?.name || 'CSV')}</h3><span class="bode-badge neutral">${bsState.dataset.shared_time ? 'Shared time axis' : 'Separate time axes'}</span></div>
        <div class="bode-channel-meta">${chips}</div>
        <div class="bode-channel-grid" style="margin-top:10px">
          <label>Input channel<select id="bode-input-channel" onchange="bodeStudioSetChannel('input',this.value)">${inputOptions}</select></label>
          <label>Output channel<select id="bode-output-channel" onchange="bodeStudioSetChannel('output',this.value)">${outputOptions}</select></label>
          <label>Circuit type<select id="bode-circuit-type" onchange="bodeStudioSetOption('circuitType',this.value)">
            <option value="auto" ${bsState.circuitType === 'auto' ? 'selected' : ''}>Auto detect</option>
            <option value="lowpass" ${bsState.circuitType === 'lowpass' ? 'selected' : ''}>Low-pass</option>
            <option value="highpass" ${bsState.circuitType === 'highpass' ? 'selected' : ''}>High-pass</option>
            <option value="bandpass" ${bsState.circuitType === 'bandpass' ? 'selected' : ''}>Band-pass</option>
          </select></label>
        </div>
        ${bsState.inputChannel && bsState.inputChannel === bsState.outputChannel ? bsNotice('error', 'Input and output channels must be different.') : ''}
        <div class="bode-action-row">
          <button type="button" onclick="bodeStudioAnalyzeFiles(this)" ${(bsState.busySweep || !bsState.inputChannel || !bsState.outputChannel || bsState.inputChannel === bsState.outputChannel) ? 'disabled' : ''}>${bsState.busySweep ? 'Analyzing CSV sweep…' : `Analyze ${bsState.files.length} CSV measurement${bsState.files.length === 1 ? '' : 's'}`}</button>
          <span class="sm">Channel selection is required and never guessed. ${bsState.files.length > 1 ? 'Use the same channel names in every file; nominal frequency is estimated per capture.' : ''}</span>
        </div>`;
    }
    uploadPanel = `<div class="bode-panel" id="bode-upload-panel">
      <div class="bode-panel-title"><h3>CSV measurements</h3><span class="bode-badge neutral">Up to ${BS_MAX_FILES} files · 12 MB each</span></div>
      <label class="bode-file-input">Upload one or more two-channel CSV files
        <input type="file" id="bode-files" accept=".csv,.tsv,.txt,text/csv" multiple onchange="bodeStudioSelectFiles(this.files)">
      </label>
      ${filesHtml}${discoveryHtml}
    </div>`;
  }

  const manualPanel = `<div class="bode-panel" id="bode-manual-panel">
    <div class="bode-panel-title"><h3>Measurement points</h3><span class="bode-badge neutral">${bsState.points.length} point${bsState.points.length === 1 ? '' : 's'}</span></div>
    <p class="sm">Add a manual frequency, gain and phase point even without a CSV. Confidence ranges from 0 to 1; values below ${BS_MIN_CONFIDENCE} are excluded from fits.</p>
    <div class="bode-manual-grid">
      <label>Frequency (Hz)<input id="bode-manual-freq" type="number" step="any" min="0.0001" value="${bsEsc(bsState.manualDraft.frequency)}" oninput="bodeStudioDraft('frequency',this.value)" onkeydown="if(event.key==='Enter')bodeStudioAddPoint()"></label>
      <label>Gain (dB)<input id="bode-manual-gain" type="number" step="any" value="${bsEsc(bsState.manualDraft.gain)}" oninput="bodeStudioDraft('gain',this.value)" onkeydown="if(event.key==='Enter')bodeStudioAddPoint()"></label>
      <label>Phase (°)<input id="bode-manual-phase" type="number" step="any" value="${bsEsc(bsState.manualDraft.phase)}" oninput="bodeStudioDraft('phase',this.value)" onkeydown="if(event.key==='Enter')bodeStudioAddPoint()"></label>
      <label>Confidence (0–1)<input id="bode-manual-confidence" type="number" step="0.01" min="0" max="1" value="${bsEsc(bsState.manualDraft.confidence)}" oninput="bodeStudioDraft('confidence',this.value)" onkeydown="if(event.key==='Enter')bodeStudioAddPoint()"></label>
    </div>
    <div class="bode-action-row"><button type="button" class="small" onclick="bodeStudioAddPoint()">Add measurement point</button></div>
    ${bsState.manualError ? bsNotice('error', bsEsc(bsState.manualError)) : ''}
    <details><summary>Comparison tolerances</summary>
      <div class="bode-manual-grid" style="margin-top:8px">
        <label>Gain tolerance (dB)<input id="bode-gain-tol" type="number" step="0.1" min="0.01" max="50" value="${bsEsc(bsState.gainTolerance)}" onchange="bodeStudioSetOption('gainTolerance',this.value)"></label>
        <label>Phase tolerance (°)<input id="bode-phase-tol" type="number" step="0.5" min="0.01" max="180" value="${bsEsc(bsState.phaseTolerance)}" onchange="bodeStudioSetOption('phaseTolerance',this.value)"></label>
      </div>
    </details>
    ${bsState.errors.length ? bsNotice('warn', `<b>Some CSV files could not be analyzed</b><ul>${bsState.errors.map((item) => `<li>${bsEsc(item.file || `File ${item.index || ''}`)}: ${bsEsc(item.detail || 'invalid measurement')}</li>`).join('')}</ul>`) : ''}
    ${bsState.analysisError ? bsNotice('error', bsEsc(bsState.analysisError)) : ''}
    ${bsPointsTableHtml()}
  </div>`;

  return `<div id="bode-studio-messages">${bsState.busySweep ? bsNotice('info', '<span class="spinner" aria-hidden="true"></span> Analyzing uploaded CSV measurements through the local API…') : ''}</div>
    ${bsPersistencePanelHtml()}
    ${uploadPanel}
    ${manualPanel}
    <div class="bode-panel" id="bode-dashboard-panel">
      <div class="bode-panel-title"><h3>Theory vs experiment dashboard</h3><span class="bode-badge neutral">${policy.hidden ? 'Exam · theory hidden' : 'Practice / authorized'}</span></div>
      ${bsDashboardHtml()}
    </div>
    ${bsPlotShellHtml()}`;
}

function bsRenderStudio() {
  const body = $('bode-studio-body');
  if (!body) return;
  const key = bsLabKey();
  if (bsState.key !== key) bsResetState(key);
  body.innerHTML = bsBodyHtml();
  bsBindCharts();
  bsRenderCharts();
}

function bsChartData() {
  const exp = bsState.experimental;
  const expPoints = [];
  if (exp && Array.isArray(exp.points)) {
    exp.points.forEach((point, index) => {
      const frequency = Number(point.frequency_hz);
      if (!Number.isFinite(frequency) || frequency <= 0) return;
      expPoints.push({
        index,
        frequency_hz: frequency,
        gain_db: Number(point.gain_db),
        phase: Number(point.phase_unwrapped_deg ?? point.phase_deg ?? 0),
        wrapped: Number(point.phase_wrapped_deg ?? point.phase_deg ?? 0),
        confidence: Number(point.confidence ?? 1),
        reliable: point.reliable !== false && !point.anomalous,
        anomalous: Boolean(point.anomalous),
        duplicate_count: Number(point.duplicate_count || 1),
        warnings: point.warnings || [],
      });
    });
  }
  expPoints.sort((a, b) => a.frequency_hz - b.frequency_hz);
  const policy = bsPolicyState();
  const hidden = bsState.theoryHidden || policy.hidden;
  const theoryPoints = [];
  if (!hidden && bsState.theory && bsState.theory.available && Array.isArray(bsState.theory.frequency_hz)) {
    const frequencies = bsState.theory.frequency_hz;
    const gains = bsState.theory.gain_db || [];
    const phases = bsState.theory.phase_deg || bsState.theory.phase_unwrapped_deg || [];
    for (let i = 0; i < frequencies.length; i += 1) {
      const frequency = Number(frequencies[i]);
      if (!Number.isFinite(frequency) || frequency <= 0) continue;
      theoryPoints.push({
        frequency_hz: frequency,
        gain_db: Number(gains[i]),
        phase: Number(phases[i] ?? 0),
      });
    }
    theoryPoints.sort((a, b) => a.frequency_hz - b.frequency_hz);
  }
  const expMarkers = [];
  const theoryMarkers = [];
  const addMarkers = (source, target, prefix) => {
    if (!source) return;
    const type = source.circuit_type || exp?.circuit_type || 'unknown';
    if (source.lower_cutoff_hz != null) target.push({ frequency_hz: Number(source.lower_cutoff_hz), kind: prefix, side: 'lower', label: type === 'bandpass' ? 'fc low' : 'fc' });
    if (source.upper_cutoff_hz != null) target.push({ frequency_hz: Number(source.upper_cutoff_hz), kind: prefix, side: 'upper', label: type === 'bandpass' ? 'fc high' : 'fc' });
  };
  addMarkers(exp, expMarkers, 'experimental');
  if (!hidden && bsState.theory && bsState.theory.available) addMarkers(bsState.theory, theoryMarkers, 'theory');
  const allFrequencies = [...expPoints.map((p) => p.frequency_hz), ...theoryPoints.map((p) => p.frequency_hz), ...expMarkers.map((m) => m.frequency_hz).filter(Number.isFinite), ...theoryMarkers.map((m) => m.frequency_hz).filter(Number.isFinite)].filter((f) => f > 0);
  const referenceLine = exp && exp.passband_gain_db != null ? Number(exp.passband_gain_db) - 3.01029995664 : null;
  let bandwidth = null;
  if (exp && exp.bandwidth_hz != null) {
    if (exp.lower_cutoff_hz != null && exp.upper_cutoff_hz != null) {
      bandwidth = { low: Number(exp.lower_cutoff_hz), high: Number(exp.upper_cutoff_hz), value: Number(exp.bandwidth_hz) };
    } else if (exp.circuit_type === 'lowpass' && exp.upper_cutoff_hz != null) {
      bandwidth = { low: null, high: Number(exp.upper_cutoff_hz), value: Number(exp.bandwidth_hz), fromZero: true };
    }
  }
  return {
    expPoints,
    theoryPoints,
    expMarkers,
    theoryMarkers,
    allFrequencies,
    referenceLine: Number.isFinite(referenceLine) ? referenceLine : null,
    bandwidth,
    hasData: expPoints.length > 0 || theoryPoints.length > 0,
  };
}

function bsCurrentRange(data) {
  const primary = data.expPoints.length
    ? [...data.expPoints.map((p) => p.frequency_hz), ...data.expMarkers.map((m) => m.frequency_hz).filter(Number.isFinite), ...(data.bandwidth ? [data.bandwidth.low, data.bandwidth.high] : [])]
    : data.theoryPoints.map((p) => p.frequency_hz);
  const usable = primary.filter((f) => Number.isFinite(f) && f > 0);
  if (!usable.length) return null;
  let lo = Math.min(...usable);
  let hi = Math.max(...usable);
  if (lo === hi) {
    lo /= 1.5;
    hi *= 1.5;
  }
  const xmin = Math.log10(lo);
  const xmax = Math.log10(hi);
  const pad = Math.max(0.04, (xmax - xmin) * 0.06);
  return { xmin: xmin - pad, xmax: xmax + pad };
}

function bsXTicks(xmin, xmax, width) {
  const span = xmax - xmin;
  const maxTicks = Math.max(3, Math.floor(width / 92));
  const ticks = [];
  const start = Math.ceil(xmin);
  const end = Math.floor(xmax);
  if (end - start + 1 >= 2 && span <= 8) {
    let exponents = [];
    for (let exponent = start; exponent <= end; exponent += 1) exponents.push(exponent);
    if (exponents.length > maxTicks) {
      const step = Math.ceil(exponents.length / maxTicks);
      exponents = exponents.filter((_, index) => index % step === 0);
    }
    exponents.forEach((exponent) => ticks.push({ x: exponent, label: bsFreq(10 ** exponent) }));
  } else {
    const count = Math.min(maxTicks, 5);
    for (let index = 0; index <= count; index += 1) {
      const x = xmin + span * index / count;
      ticks.push({ x, label: bsFreq(10 ** x) });
    }
  }
  return ticks;
}

function bsMinorXTicks(xmin, xmax, width) {
  if (width < 360) return [];
  const span = xmax - xmin;
  if (span < 0.75 || span > 6) return [];
  const ticks = [];
  for (let exponent = Math.floor(xmin); exponent <= Math.ceil(xmax); exponent += 1) {
    for (let factor = 2; factor <= 9; factor += 1) {
      const x = exponent + Math.log10(factor);
      if (x > xmin && x < xmax) ticks.push(x);
    }
  }
  return ticks;
}

function bsYTicks(ymin, ymax) {
  const ticks = [];
  for (let index = 0; index <= 5; index += 1) {
    ticks.push(ymin + (ymax - ymin) * index / 5);
  }
  return ticks;
}

function bsPanelModel(data, width, height, kind, view) {
  const compact = width < 500;
  const left = compact ? 58 : 62;
  const rightMargin = compact ? 10 : 16;
  const top = 16;
  const bottomMargin = 34;
  const plotW = Math.max(40, width - left - rightMargin);
  const plotH = Math.max(40, height - top - bottomMargin);
  const right = left + plotW;
  const bottom = height - bottomMargin;
  const xmin = view.xmin;
  const xmax = view.xmax;
  const values = [];
  const inView = (point) => {
    const logF = Math.log10(point.frequency_hz);
    return logF >= xmin && logF <= xmax;
  };
  const visibleExp = data.expPoints.filter(inView);
  const visibleTheory = data.theoryPoints.filter(inView);
  const expValues = visibleExp.length ? visibleExp : data.expPoints;
  const theoryValues = visibleTheory.length ? visibleTheory : data.theoryPoints;
  expValues.forEach((point) => values.push(kind === 'gain' ? point.gain_db : point.phase));
  theoryValues.forEach((point) => values.push(kind === 'gain' ? point.gain_db : point.phase));
  if (kind === 'gain' && data.referenceLine != null) values.push(data.referenceLine);
  if (!values.length) {
    return { left, right, top, bottom, plotW, plotH, xmin, xmax, ymin: -1, ymax: 1, xticks: bsXTicks(xmin, xmax, width), yticks: bsYTicks(-1, 1), minorX: [] };
  }
  let ymin = Math.min(...values);
  let ymax = Math.max(...values);
  if (ymax - ymin < 0.5) {
    const mid = 0.5 * (ymin + ymax);
    ymin = mid - 1;
    ymax = mid + 1;
  }
  const pad = (ymax - ymin) * 0.12;
  ymin -= pad;
  ymax += pad;
  return {
    left, right, top, bottom, plotW, plotH, xmin, xmax, ymin, ymax,
    xticks: bsXTicks(xmin, xmax, width),
    yticks: bsYTicks(ymin, ymax),
    minorX: bsMinorXTicks(xmin, xmax, width),
    px: (logF) => left + plotW * (logF - xmin) / (xmax - xmin),
    py: (value) => bottom - plotH * (value - ymin) / (ymax - ymin),
  };
}

function bsDrawEmpty(ctx, width, height, message) {
  ctx.fillStyle = '#9fc0d0';
  ctx.font = '13px "Segoe UI", Arial, sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(message, width / 2, height / 2);
}

function bsMarkerLabel(marker) {
  return `${marker.kind === 'theory' ? 'Theory' : 'Exp'} ${marker.label} ${bsFreq(marker.frequency_hz)}`;
}

function bsDrawPanel(ctx, width, height, kind, data, view) {
  const model = bsPanelModel(data, width, height, kind, view);
  const { left, right, top, bottom, plotW, plotH, xmin, xmax, ymin, ymax } = model;
  const px = (logF) => left + plotW * (logF - xmin) / (xmax - xmin);
  const py = (value) => bottom - plotH * (value - ymin) / (ymax - ymin);
  model.px = px;
  model.py = py;
  if (!data.hasData) {
    bsDrawEmpty(ctx, width, height, 'Add measurement points to plot the experimental Bode response.');
    return model;
  }
  ctx.save();
  ctx.lineWidth = 1;
  ctx.font = '11px Consolas, "Segoe UI", monospace';
  // Minor log-frequency grid.
  ctx.strokeStyle = 'rgba(143, 188, 209, 0.10)';
  model.minorX.forEach((logF) => {
    const x = px(logF);
    ctx.beginPath();
    ctx.moveTo(x, top);
    ctx.lineTo(x, bottom);
    ctx.stroke();
  });
  // Major grid and x labels.
  ctx.strokeStyle = 'rgba(143, 188, 209, 0.18)';
  ctx.fillStyle = '#9fc0d0';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'top';
  model.xticks.forEach((tick) => {
    const x = px(tick.x);
    ctx.beginPath();
    ctx.moveTo(x, top);
    ctx.lineTo(x, bottom);
    ctx.stroke();
    ctx.fillText(tick.label, x, bottom + 8);
  });
  // Horizontal grid and y labels.
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  model.yticks.forEach((value) => {
    const y = py(value);
    ctx.strokeStyle = 'rgba(143, 188, 209, 0.16)';
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(left + plotW, y);
    ctx.stroke();
    ctx.fillStyle = '#9fc0d0';
    const label = kind === 'gain' ? `${bsNum(value, 3)} dB` : `${bsNum(value, 3)}°`;
    ctx.fillText(label, left - 6, y);
  });
  // Border / axes.
  ctx.strokeStyle = 'rgba(159, 192, 208, 0.45)';
  ctx.strokeRect(left, top, plotW, plotH);
  ctx.textAlign = 'left';
  ctx.textBaseline = 'bottom';
  ctx.fillStyle = '#9fc0d0';
  ctx.font = '10.5px "Segoe UI", Arial, sans-serif';
  ctx.fillText(kind === 'gain' ? 'Gain (dB)' : 'Phase (°)', left, top - 3);

  ctx.save();
  ctx.beginPath();
  ctx.rect(left, top, plotW, plotH);
  ctx.clip();
  // Bandwidth band.
  if (kind === 'gain' && data.bandwidth) {
    const x2 = px(Math.log10(data.bandwidth.high));
    const x1 = data.bandwidth.low != null ? px(Math.log10(data.bandwidth.low)) : left;
    ctx.fillStyle = 'rgba(79, 224, 196, 0.10)';
    ctx.fillRect(Math.min(x1, x2), top, Math.abs(x2 - x1), plotH);
  }
  // -3 dB reference line.
  if (kind === 'gain' && data.referenceLine != null) {
    const y = py(data.referenceLine);
    ctx.strokeStyle = '#ffd166';
    ctx.lineWidth = 1.5;
    ctx.setLineDash([6, 4]);
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(left + plotW, y);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = '#ffd166';
    ctx.font = '10.5px Consolas, monospace';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'bottom';
    ctx.fillText(`-3 dB reference (${bsNum(data.referenceLine, 3)} dB)`, left + plotW - 4, y - 3);
  }
  // Cutoff markers.
  [...data.theoryMarkers, ...data.expMarkers].forEach((marker) => {
    if (!Number.isFinite(marker.frequency_hz) || marker.frequency_hz <= 0) return;
    const logF = Math.log10(marker.frequency_hz);
    if (logF < xmin || logF > xmax) return;
    const x = px(logF);
    ctx.strokeStyle = marker.kind === 'theory' ? '#ffb45c' : '#4fe0c4';
    ctx.lineWidth = 1.4;
    ctx.setLineDash(marker.kind === 'theory' ? [3, 3] : [7, 4]);
    ctx.beginPath();
    ctx.moveTo(x, top);
    ctx.lineTo(x, bottom);
    ctx.stroke();
    ctx.setLineDash([]);
  });
  // Series paths.
  const drawSeries = (points, color, dashed, key) => {
    if (!points.length) return;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = key === 'experimental' ? 2.4 : 2;
    ctx.setLineDash(dashed);
    ctx.beginPath();
    let started = false;
    points.forEach((point) => {
      const logF = Math.log10(point.frequency_hz);
      const x = px(logF);
      const y = py(key === 'gain' ? point.gain_db : point.phase);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    });
    if (points.length > 1) ctx.stroke();
    ctx.setLineDash([]);
    points.forEach((point) => {
      const x = px(Math.log10(point.frequency_hz));
      const y = py(key === 'gain' ? point.gain_db : point.phase);
      if (key === 'experimental') {
        if (point.reliable) {
          ctx.beginPath();
          ctx.arc(x, y, 3.5, 0, Math.PI * 2);
          ctx.fillStyle = '#4fe0c4';
          ctx.fill();
        } else {
          ctx.strokeStyle = '#ff6b6b';
          ctx.lineWidth = 2;
          ctx.strokeRect(x - 4, y - 4, 8, 8);
          ctx.beginPath();
          ctx.moveTo(x - 4, y - 4);
          ctx.lineTo(x + 4, y + 4);
          ctx.moveTo(x + 4, y - 4);
          ctx.lineTo(x - 4, y + 4);
          ctx.stroke();
        }
      }
    });
  };
  drawSeries(data.theoryPoints, '#ffb45c', [7, 5], kind);
  drawSeries(data.expPoints, '#4fe0c4', [], kind);
  // Synchronized hover crosshair and nearest points.
  if (bsState.hoverLogF != null && bsState.hoverLogF >= xmin && bsState.hoverLogF <= xmax) {
    const hx = px(bsState.hoverLogF);
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.48)';
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(hx, top);
    ctx.lineTo(hx, bottom);
    ctx.stroke();
    ctx.setLineDash([]);
    const nearest = (points) => {
      let best = null;
      let distance = Infinity;
      points.forEach((point) => {
        const d = Math.abs(Math.log10(point.frequency_hz) - bsState.hoverLogF);
        if (d < distance) {
          distance = d;
          best = point;
        }
      });
      return best;
    };
    const expPoint = nearest(data.expPoints);
    if (expPoint) {
      const x = px(Math.log10(expPoint.frequency_hz));
      const y = py(kind === 'gain' ? expPoint.gain_db : expPoint.phase);
      ctx.beginPath();
      ctx.arc(x, y, 5, 0, Math.PI * 2);
      ctx.strokeStyle = expPoint.reliable ? '#ffffff' : '#ff6b6b';
      ctx.lineWidth = 2;
      ctx.stroke();
    }
    const theoryPoint = nearest(data.theoryPoints);
    if (theoryPoint) {
      const x = px(Math.log10(theoryPoint.frequency_hz));
      const y = py(kind === 'gain' ? theoryPoint.gain_db : theoryPoint.phase);
      ctx.beginPath();
      ctx.arc(x, y, 4, 0, Math.PI * 2);
      ctx.strokeStyle = '#ffb45c';
      ctx.lineWidth = 2;
      ctx.stroke();
    }
  }
  ctx.restore();
  // Marker labels above plot (after clip restore).
  const markerLabels = [...data.theoryMarkers, ...data.expMarkers]
    .filter((marker) => Number.isFinite(marker.frequency_hz) && marker.frequency_hz > 0 && Math.log10(marker.frequency_hz) >= xmin && Math.log10(marker.frequency_hz) <= xmax)
    .sort((a, b) => a.frequency_hz - b.frequency_hz);
  const seen = [];
  markerLabels.forEach((marker) => {
    const label = bsMarkerLabel(marker);
    const x = px(Math.log10(marker.frequency_hz));
    ctx.font = '10px Consolas, monospace';
    if (seen.some((entry) => entry.label === label && Math.abs(entry.x - x) < 1)) return;
    seen.push({ label, x });
  });
  if (kind === 'gain' && data.bandwidth) {
    ctx.fillStyle = '#7cebd9';
    ctx.font = '10.5px Consolas, monospace';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    ctx.fillText(`BW ${bsFreq(data.bandwidth.value)}`, left + 6, top + 4);
  }
  if (kind === 'gain' && seen.length) {
    ctx.font = '10px Consolas, monospace';
    ctx.textBaseline = 'top';
    seen.forEach((entry, index) => {
      ctx.textAlign = entry.x > left + plotW * 0.65 ? 'right' : 'left';
      const tx = entry.x > left + plotW * 0.65 ? entry.x - 4 : entry.x + 4;
      const ty = bottom - 32 - (index % 2) * 13;
      ctx.fillStyle = entry.label.startsWith('Theory') ? '#ffb45c' : '#7cebd9';
      ctx.fillText(entry.label, tx, ty);
    });
  }
  ctx.restore();
  return model;
}

function bsRenderCharts() {
  const mag = $('bode-mag-canvas');
  const phase = $('bode-phase-canvas');
  const data = bsChartData();
  bsState.lastPlotData = data;
  const full = bsCurrentRange(data);
  if (!full) {
    bsState.lastPlotData = data;
  }
  const view = bsState.view || full;
  [['gain', mag], ['phase', phase]].forEach(([kind, canvas]) => {
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(200, Math.floor(rect.width || canvas.clientWidth || 520));
    const height = Math.max(170, Math.floor(rect.height || canvas.clientHeight || 260));
    const dpr = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    if (!data.hasData || !view) {
      bsDrawEmpty(ctx, width, height, 'Add measurements to plot the Bode response.');
      canvas._bsGeom = null;
      return;
    }
    canvas._bsGeom = bsDrawPanel(ctx, width, height, kind, data, view);
  });
  bsUpdateTooltip();
}

function bsUpdateTooltip() {
  const data = bsState.lastPlotData;
  const magTip = $('bode-mag-tooltip');
  const phaseTip = $('bode-phase-tooltip');
  if (magTip) magTip.style.display = 'none';
  if (phaseTip) phaseTip.style.display = 'none';
  if (!data || bsState.hoverLogF == null || bsState.hoverPanel == null) return;
  const tip = $(bsState.hoverPanel === 'phase' ? 'bode-phase-tooltip' : 'bode-mag-tooltip');
  const canvas = $(bsState.hoverPanel === 'phase' ? 'bode-phase-canvas' : 'bode-mag-canvas');
  if (!tip || !canvas || !canvas._bsGeom) return;
  const geom = canvas._bsGeom;
  const logF = bsState.hoverLogF;
  if (logF < geom.xmin || logF > geom.xmax) return;
  const nearest = (points) => {
    let best = null;
    let distance = Infinity;
    points.forEach((point) => {
      const d = Math.abs(Math.log10(point.frequency_hz) - logF);
      if (d < distance) {
        distance = d;
        best = point;
      }
    });
    return best;
  };
  const exp = nearest(data.expPoints);
  const theoryPoint = nearest(data.theoryPoints);
  const shownFrequency = exp ? exp.frequency_hz : (theoryPoint ? theoryPoint.frequency_hz : 10 ** logF);
  let html = `<b>${bsEsc(bsFreq(shownFrequency))}</b>`;
  if (exp) {
    html += `<br>Experimental: ${bsNum(exp.gain_db, 3)} dB, ${bsNum(exp.phase, 2)}°`;
    html += exp.reliable
      ? `<br>Confidence: ${Math.round(exp.confidence * 100)}%`
      : `<br><span class="bad">Unreliable · confidence ${Math.round(exp.confidence * 100)}%</span>`;
    if (exp.anomalous) html += '<br><span class="bad">Anomalous measurement flagged by local consistency check</span>';
    if (exp.warnings?.length) html += `<br><span class="bad">${bsEsc(String(exp.warnings[0]).slice(0, 120))}</span>`;
  } else {
    html += '<br>Experimental: no point nearby';
  }
  if (bsState.theoryHidden || bsPolicyState().hidden) {
    html += '<br><span class="theory">Theory: hidden in Exam mode</span>';
  } else if (theoryPoint) {
    html += `<br><span class="theory">Theory: ${bsNum(theoryPoint.gain_db, 3)} dB, ${bsNum(theoryPoint.phase, 2)}°</span>`;
  }
  if (!bsState.theoryHidden && !bsPolicyState().hidden && bsState.comparison && exp) {
    const cmpPoint = (bsState.comparison.points || []).reduce((best, point) => {
      const d = Math.abs(Math.log10(point.frequency_hz) - Math.log10(exp.frequency_hz));
      return !best || d < best.d ? { point, d } : best;
    }, null);
    if (cmpPoint && cmpPoint.d < 0.03) {
      html += `<br>Δ gain ${bsNum(cmpPoint.point.gain_deviation_db, 3)} dB · Δ phase ${bsNum(cmpPoint.point.phase_deviation_deg, 2)}°`;
    }
  }
  tip.innerHTML = html;
  tip.style.display = 'block';
  const x = geom.px(logF);
  const wrap = canvas.parentElement;
  const wrapWidth = wrap ? wrap.clientWidth : 300;
  const tipWidth = tip.offsetWidth || 190;
  const left = Math.max(4, Math.min(wrapWidth - tipWidth - 4, x + 12));
  tip.style.left = `${left}px`;
  tip.style.top = '8px';
}

function bsBindCharts() {
  if (bsState.resizeObserver) {
    bsState.resizeObserver.disconnect();
    bsState.resizeObserver = null;
  }
  const shell = $('bode-plot-shell');
  if (shell && window.ResizeObserver) {
    bsState.resizeObserver = new ResizeObserver(() => bsRenderCharts());
    bsState.resizeObserver.observe(shell);
  }
  [['gain', 'bode-mag-canvas', 'mag'], ['phase', 'bode-phase-canvas', 'phase']].forEach(([kind, id, panel]) => {
    const canvas = $(id);
    if (!canvas) return;
    const locate = (event) => {
      const geom = canvas._bsGeom;
      if (!geom) return;
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      if (x < geom.left || x > geom.left + geom.plotW) {
        bsState.hoverLogF = null;
        bsState.hoverPanel = null;
        bsRenderCharts();
        return;
      }
      bsState.hoverLogF = geom.xmin + (x - geom.left) / geom.plotW * (geom.xmax - geom.xmin);
      bsState.hoverPanel = panel;
      bsRenderCharts();
    };
    canvas.addEventListener('pointermove', locate);
    canvas.addEventListener('pointerdown', locate);
    canvas.addEventListener('pointerleave', () => {
      if (bsState.hoverPanel === panel) {
        bsState.hoverLogF = null;
        bsState.hoverPanel = null;
        bsRenderCharts();
      }
    });
    canvas.addEventListener('wheel', (event) => {
      event.preventDefault();
      const geom = canvas._bsGeom;
      const data = bsChartData();
      const full = bsCurrentRange(data);
      if (!geom || !full) return;
      const rect = canvas.getBoundingClientRect();
      const x = Math.max(geom.left, Math.min(geom.left + geom.plotW, event.clientX - rect.left));
      const anchor = geom.xmin + (x - geom.left) / geom.plotW * (geom.xmax - geom.xmin);
      bsZoomAround(anchor, event.deltaY < 0 ? 0.82 : 1 / 0.82);
    }, { passive: false });
  });
}

function bsZoomAround(anchor, factor) {
  const data = bsChartData();
  const full = bsCurrentRange(data);
  if (!full) return;
  const current = bsState.view || full;
  const span = current.xmax - current.xmin;
  const fullSpan = full.xmax - full.xmin;
  const minSpan = Math.max(0.02, fullSpan / 500);
  const newSpan = Math.min(fullSpan, Math.max(minSpan, span * factor));
  const ratio = (anchor - current.xmin) / span;
  let xmin = anchor - ratio * newSpan;
  let xmax = xmin + newSpan;
  if (xmin < full.xmin) {
    xmax += full.xmin - xmin;
    xmin = full.xmin;
  }
  if (xmax > full.xmax) {
    xmin -= xmax - full.xmax;
    xmax = full.xmax;
  }
  bsState.view = { xmin, xmax };
  bsRenderCharts();
}

function bodeStudioZoom(factor) {
  const data = bsChartData();
  const full = bsCurrentRange(data);
  if (!full) return;
  const current = bsState.view || full;
  bsZoomAround(0.5 * (current.xmin + current.xmax), factor);
}

function bodeStudioResetZoom() {
  bsState.view = null;
  bsState.hoverLogF = null;
  bsState.hoverPanel = null;
  bsRenderCharts();
}

function bsExportView() {
  const data = bsChartData();
  if (!data.hasData) return null;
  const full = bsCurrentRange(data);
  return { data, view: bsState.view || full };
}

function bsDownloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function bsExportTitle() {
  return (typeof lab !== 'undefined' && lab && lab.title) ? `ScopeSense Bode Plot — ${lab.title}` : 'ScopeSense Experimental Bode Plot';
}

function bodeStudioExportPng() {
  const exported = bsExportView();
  if (!exported) {
    if (typeof toast === 'function') toast('Add measurements before exporting a plot.');
    return;
  }
  const canvas = document.createElement('canvas');
  const width = 1200;
  const height = 830;
  const dpr = 1;
  canvas.width = width * dpr;
  canvas.height = height * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.fillStyle = '#0d293c';
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = '#ffffff';
  ctx.font = '600 22px "Segoe UI", Arial, sans-serif';
  ctx.textAlign = 'left';
  ctx.textBaseline = 'top';
  ctx.fillText(bsExportTitle(), 40, 26);
  ctx.fillStyle = '#9fc0d0';
  ctx.font = '12px "Segoe UI", Arial, sans-serif';
  ctx.fillText('Experimental measurements vs approved simulation · logarithmic frequency axis', 40, 58);
  ctx.fillStyle = '#4fe0c4';
  ctx.fillRect(40, 82, 26, 3);
  ctx.fillStyle = '#e7f4f8';
  ctx.font = '12px "Segoe UI", Arial, sans-serif';
  ctx.fillText('Experimental', 74, 76);
  ctx.strokeStyle = '#ffb45c';
  ctx.setLineDash([7, 5]);
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(170, 84);
  ctx.lineTo(196, 84);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = '#ffb45c';
  ctx.fillText('Theory', 204, 76);
  ctx.save();
  ctx.translate(40, 110);
  ctx.fillStyle = '#0a2132';
  ctx.fillRect(0, 0, 1120, 320);
  ctx.fillStyle = '#ffffff';
  ctx.font = '600 15px "Segoe UI", Arial, sans-serif';
  ctx.fillText('Magnitude vs Frequency', 12, 10);
  ctx.translate(0, 18);
  bsDrawPanel(ctx, 1120, 295, 'gain', exported.data, exported.view);
  ctx.restore();
  ctx.save();
  ctx.translate(40, 450);
  ctx.fillStyle = '#0a2132';
  ctx.fillRect(0, 0, 1120, 320);
  ctx.fillStyle = '#ffffff';
  ctx.font = '600 15px "Segoe UI", Arial, sans-serif';
  ctx.fillText('Phase vs Frequency', 12, 10);
  ctx.translate(0, 18);
  bsDrawPanel(ctx, 1120, 295, 'phase', exported.data, exported.view);
  ctx.restore();
  ctx.fillStyle = '#9fc0d0';
  ctx.font = '11px "Segoe UI", Arial, sans-serif';
  ctx.fillText('Generated locally by ScopeSense · no external assets', 40, 792);
  if (canvas.toBlob) canvas.toBlob((blob) => { if (blob) bsDownloadBlob(blob, 'ScopeSense-Bode.png'); }, 'image/png');
  else bsDownloadBlob(new Blob([canvas.toDataURL('image/png')], { type: 'image/png' }), 'ScopeSense-Bode.png');
}

function bsSvgPanel(data, view, kind, width, height, clipId, title) {
  const model = bsPanelModel(data, width, height, kind, view);
  const { left, right, top, bottom, plotW, plotH, xmin, xmax, ymin, ymax } = model;
  const px = (logF) => left + plotW * (logF - xmin) / (xmax - xmin);
  const py = (value) => bottom - plotH * (value - ymin) / (ymax - ymin);
  const parts = [];
  parts.push(`<rect x="0" y="0" width="${width}" height="${height}" fill="#0a2132" rx="10"/>`);
  parts.push(`<text x="12" y="22" fill="#ffffff" font-family="Segoe UI,Arial,sans-serif" font-size="15" font-weight="600">${bsEsc(title)}</text>`);
  parts.push(`<defs><clipPath id="${clipId}"><rect x="${left}" y="${top}" width="${plotW}" height="${plotH}"/></clipPath></defs>`);
  parts.push(`<g clip-path="url(#${clipId})">`);
  model.minorX.forEach((logF) => parts.push(`<line x1="${px(logF).toFixed(2)}" y1="${top}" x2="${px(logF).toFixed(2)}" y2="${bottom}" stroke="#8fbcd1" stroke-opacity="0.10"/>`));
  if (kind === 'gain' && data.bandwidth) {
    const x2 = px(Math.log10(data.bandwidth.high));
    const x1 = data.bandwidth.low != null ? px(Math.log10(data.bandwidth.low)) : left;
    parts.push(`<rect x="${Math.min(x1, x2).toFixed(2)}" y="${top}" width="${Math.abs(x2 - x1).toFixed(2)}" height="${plotH}" fill="#4fe0c4" fill-opacity="0.10"/>`);
  }
  if (kind === 'gain' && data.referenceLine != null) {
    const y = py(data.referenceLine);
    parts.push(`<line x1="${left}" y1="${y.toFixed(2)}" x2="${left + plotW}" y2="${y.toFixed(2)}" stroke="#ffd166" stroke-width="1.5" stroke-dasharray="6 4"/>`);
    parts.push(`<text x="${left + plotW - 4}" y="${(y - 4).toFixed(2)}" text-anchor="end" fill="#ffd166" font-family="Consolas,monospace" font-size="10.5">-3 dB reference (${bsNum(data.referenceLine, 3)} dB)</text>`);
  }
  [...data.theoryMarkers, ...data.expMarkers].forEach((marker) => {
    if (!Number.isFinite(marker.frequency_hz) || marker.frequency_hz <= 0) return;
    const logF = Math.log10(marker.frequency_hz);
    if (logF < xmin || logF > xmax) return;
    const x = px(logF);
    parts.push(`<line x1="${x.toFixed(2)}" y1="${top}" x2="${x.toFixed(2)}" y2="${bottom}" stroke="${marker.kind === 'theory' ? '#ffb45c' : '#4fe0c4'}" stroke-width="1.4" stroke-dasharray="${marker.kind === 'theory' ? '3 3' : '7 4'}"/>`);
  });
  const pathOf = (points, key) => points.map((point, index) => `${index === 0 ? 'M' : 'L'}${px(Math.log10(point.frequency_hz)).toFixed(2)} ${py(key === 'gain' ? point.gain_db : point.phase).toFixed(2)}`).join(' ');
  if (data.theoryPoints.length) {
    parts.push(`<path d="${pathOf(data.theoryPoints, kind)}" fill="none" stroke="#ffb45c" stroke-width="2" stroke-dasharray="7 5"/>`);
  }
  if (data.expPoints.length) {
    parts.push(`<path d="${pathOf(data.expPoints, kind)}" fill="none" stroke="#4fe0c4" stroke-width="2.4"/>`);
    data.expPoints.forEach((point) => {
      const x = px(Math.log10(point.frequency_hz)).toFixed(2);
      const y = py(kind === 'gain' ? point.gain_db : point.phase).toFixed(2);
      if (point.reliable) {
        parts.push(`<circle cx="${x}" cy="${y}" r="3.5" fill="#4fe0c4"/>`);
      } else {
        parts.push(`<rect x="${(Number(x) - 4).toFixed(2)}" y="${(Number(y) - 4).toFixed(2)}" width="8" height="8" fill="none" stroke="#ff6b6b" stroke-width="2"/><path d="M${Number(x) - 4} ${Number(y) - 4}L${Number(x) + 4} ${Number(y) + 4}M${Number(x) + 4} ${Number(y) - 4}L${Number(x) - 4} ${Number(y) + 4}" stroke="#ff6b6b" stroke-width="1.8"/>`);
      }
    });
  }
  parts.push('</g>');
  model.xticks.forEach((tick) => {
    const x = px(tick.x);
    parts.push(`<line x1="${x.toFixed(2)}" y1="${top}" x2="${x.toFixed(2)}" y2="${bottom}" stroke="#8fbcd1" stroke-opacity="0.18"/>`);
    parts.push(`<text x="${x.toFixed(2)}" y="${bottom + 18}" text-anchor="middle" fill="#9fc0d0" font-family="Consolas,monospace" font-size="11">${bsEsc(tick.label)}</text>`);
  });
  model.yticks.forEach((value) => {
    const y = py(value);
    parts.push(`<line x1="${left}" y1="${y.toFixed(2)}" x2="${left + plotW}" y2="${y.toFixed(2)}" stroke="#8fbcd1" stroke-opacity="0.16"/>`);
    const label = kind === 'gain' ? `${bsNum(value, 3)} dB` : `${bsNum(value, 3)}°`;
    parts.push(`<text x="${left - 6}" y="${(y + 4).toFixed(2)}" text-anchor="end" fill="#9fc0d0" font-family="Consolas,monospace" font-size="11">${bsEsc(label)}</text>`);
  });
  parts.push(`<rect x="${left}" y="${top}" width="${plotW}" height="${plotH}" fill="none" stroke="#9fc0d0" stroke-opacity="0.45"/>`);
  if (kind === 'gain' && data.bandwidth) {
    parts.push(`<text x="${left + 6}" y="${top + 16}" fill="#7cebd9" font-family="Consolas,monospace" font-size="10.5">BW ${bsEsc(bsFreq(data.bandwidth.value))}</text>`);
  }
  if (kind === 'gain') {
    const entries = [];
    [...data.theoryMarkers, ...data.expMarkers]
      .filter((marker) => Number.isFinite(marker.frequency_hz) && marker.frequency_hz > 0 && Math.log10(marker.frequency_hz) >= xmin && Math.log10(marker.frequency_hz) <= xmax)
      .sort((a, b) => a.frequency_hz - b.frequency_hz)
      .forEach((marker) => {
        const label = bsMarkerLabel(marker);
        const x = px(Math.log10(marker.frequency_hz));
        if (entries.some((entry) => entry.label === label && Math.abs(entry.x - x) < 1)) return;
        entries.push({ label, x, kind: marker.kind });
      });
    entries.forEach((entry, index) => {
      const rightSide = entry.x > left + plotW * 0.65;
      const tx = rightSide ? entry.x - 4 : entry.x + 4;
      const ty = bottom - 34 - (index % 2) * 12;
      parts.push(`<text x="${tx.toFixed(2)}" y="${ty.toFixed(2)}" text-anchor="${rightSide ? 'end' : 'start'}" fill="${entry.kind === 'theory' ? '#ffb45c' : '#7cebd9'}" font-family="Consolas,monospace" font-size="10">${bsEsc(entry.label)}</text>`);
    });
  }
  return parts.join('');
}

function bodeStudioExportSvg() {
  const exported = bsExportView();
  if (!exported) {
    if (typeof toast === 'function') toast('Add measurements before exporting a plot.');
    return null;
  }
  const width = 1200;
  const height = 830;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
  <rect width="${width}" height="${height}" fill="#0d293c"/>
  <text x="40" y="48" fill="#ffffff" font-family="Segoe UI,Arial,sans-serif" font-size="22" font-weight="600">${bsEsc(bsExportTitle())}</text>
  <text x="40" y="72" fill="#9fc0d0" font-family="Segoe UI,Arial,sans-serif" font-size="12">Experimental measurements vs approved simulation · logarithmic frequency axis</text>
  <line x1="40" y1="92" x2="66" y2="92" stroke="#4fe0c4" stroke-width="3"/>
  <text x="74" y="96" fill="#e7f4f8" font-family="Segoe UI,Arial,sans-serif" font-size="12">Experimental</text>
  <line x1="170" y1="92" x2="196" y2="92" stroke="#ffb45c" stroke-width="2" stroke-dasharray="7 5"/>
  <text x="204" y="96" fill="#ffb45c" font-family="Segoe UI,Arial,sans-serif" font-size="12">Theory</text>
  <g transform="translate(40,116)">${bsSvgPanel(exported.data, exported.view, 'gain', 1120, 310, 'bode-clip-gain', 'Magnitude vs Frequency')}</g>
  <g transform="translate(40,456)">${bsSvgPanel(exported.data, exported.view, 'phase', 1120, 310, 'bode-clip-phase', 'Phase vs Frequency')}</g>
  <text x="40" y="798" fill="#9fc0d0" font-family="Segoe UI,Arial,sans-serif" font-size="11">Generated locally by ScopeSense · no external assets</text>
</svg>`;
  bsDownloadBlob(new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }), 'ScopeSense-Bode.svg');
  return svg;
}

/*
 * Browser-side helper suite for Phase 4 real-Chrome validation.
 * Loaded by tools/bode_phase4_runner.py; each function drives the real UI and
 * returns a JSON-serializable result for assertions in the runner.
 */
(() => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const waitFor = async (predicate, label, timeout = 45000) => {
    const deadline = Date.now() + timeout;
    let lastError = null;
    while (Date.now() < deadline) {
      try {
        const value = await predicate();
        if (value) return value;
      } catch (error) {
        lastError = error;
      }
      await sleep(120);
    }
    throw new Error(`Timed out waiting for ${label}${lastError ? ` (${lastError.message})` : ''}`);
  };
  const clickTab = async (name) => {
    const button = Array.from(document.querySelectorAll('.tabs button')).find((item) =>
      item.textContent.trim().toLowerCase().includes(name.toLowerCase())
    );
    if (!button) throw new Error(`Tab not found: ${name}`);
    button.click();
  };
  const waitStudioReady = async () => {
    await waitFor(
      () =>
        Boolean(document.getElementById('bode-studio-body')) &&
        Boolean(bsState.loaded) &&
        bsState.key === bsLabKey() &&
        bsState.saveStatus !== 'loading' &&
        !bsState.discovering &&
        !bsState.analyzing &&
        !bsState.saving,
      'Bode Studio ready'
    );
    await sleep(180);
  };
  const ensureErrors = () => {
    if (!window.__phase4UiErrors) {
      window.__phase4UiErrors = [];
      window.addEventListener('error', (event) =>
        window.__phase4UiErrors.push(String(event.message || event.error))
      );
      window.addEventListener('unhandledrejection', (event) =>
        window.__phase4UiErrors.push(String(event.reason))
      );
    }
  };
  const fillLogin = async (username, password) => {
    await waitFor(() => Boolean(document.getElementById('signin')), 'login form');
    document.getElementById('username').value = username;
    document.getElementById('password').value = password;
    document.getElementById('signin').requestSubmit();
    await waitFor(
      () => document.querySelectorAll('.experiment').length > 0,
      'experiment library'
    );
    await sleep(150);
  };
  const login = async (username = 'student', password = 'Scope471!') => {
    ensureErrors();
    if (!document.getElementById('signin')) {
      const signed = document.querySelector('.top .sub')?.textContent || '';
      if (signed === username) {
        await goHome();
        await waitFor(() => document.querySelectorAll('.experiment').length > 0, 'experiment library');
        return { username, alreadySignedIn: true };
      }
      const logout = Array.from(document.querySelectorAll('button')).find(
        (item) => item.textContent.trim() === 'Sign out'
      );
      if (logout) logout.click();
    }
    await fillLogin(username, password);
    return { username, alreadySignedIn: false };
  };
  const goHome = async () => {
    if (document.querySelectorAll('.experiment').length > 0) return;
    const homeButton = Array.from(document.querySelectorAll('button')).find((item) =>
      item.textContent.includes('All experiments')
    );
    if (homeButton) homeButton.click();
    else if (typeof home === 'function') await home();
    await waitFor(() => document.querySelectorAll('.experiment').length > 0, 'experiment cards');
  };
  const openLabByTitle = async (title) => {
    await goHome();
    await waitFor(() => document.querySelectorAll('.experiment').length > 0, 'experiment cards');
    const card = Array.from(document.querySelectorAll('.experiment')).find((item) =>
      (item.querySelector('h2')?.textContent || '').includes(title)
    );
    if (!card) throw new Error(`Experiment card not found: ${title}`);
    card.querySelector('button').click();
    await waitFor(() => Boolean(document.querySelector('.tabs')), 'experiment tabs');
    await waitFor(() => Boolean(lab), 'lab loaded');
    return lab.id;
  };
  const openLabById = async (id, title = '') => {
    await goHome();
    await waitFor(
      () => document.querySelectorAll('.experiment').length > 0,
      'experiment cards'
    );
    let card = null;
    if (title) {
      card = Array.from(document.querySelectorAll('.experiment')).find((item) =>
        (item.querySelector('h2')?.textContent || '').includes(title)
      );
    }
    if (!card) {
      const button = Array.from(document.querySelectorAll('.experiment button')).find(
        (item) => (item.getAttribute('onclick') || '').includes(`openLab(${id}`)
      );
      card = button?.closest('.experiment');
      if (button) {
        button.click();
        await waitFor(() => Boolean(document.querySelector('.tabs')), 'experiment tabs');
        await waitFor(() => Boolean(lab) && lab.id === id, 'lab loaded');
        return lab.id;
      }
    }
    if (!card) throw new Error(`Experiment card not found for id ${id}`);
    card.querySelector('button').click();
    await waitFor(() => Boolean(document.querySelector('.tabs')), 'experiment tabs');
    await waitFor(() => Boolean(lab), 'lab loaded');
    return lab.id;
  };
  const openCircuitBode = async () => {
    await waitFor(() => Boolean(document.querySelector('.tabs')), 'experiment tabs');
    await clickTab('Circuit & Bode');
    await waitStudioReady();
  };
  const csvTextFor = (frequency, fc = 1591.5494309189535) => {
    const x = frequency / fc;
    const hRe = 1 / (1 + x * x);
    const hIm = -x / (1 + x * x);
    const gain = Math.hypot(hRe, hIm);
    const phase = Math.atan2(hIm, hRe);
    const cycles = 9.37;
    const samplesPerCycle = 40;
    const samples = Math.round(cycles * samplesPerCycle);
    const fs = frequency * samplesPerCycle;
    const lines = ['ScopeSense Phase 4 UI', 'Model,P4-UI', 'Time (ms),Input (mV),Output (V)'];
    for (let index = 0; index < samples; index += 1) {
      const t = index / fs;
      const phi = 0.2;
      const vin = 0.1 + Math.sin(2 * Math.PI * frequency * t + phi);
      const vout = 0.2 + gain * Math.sin(2 * Math.PI * frequency * t + phi + phase);
      lines.push(
        `${(t * 1e3).toExponential(12)},${(vin * 1e3).toExponential(12)},${vout.toExponential(12)}`
      );
    }
    return `${lines.join('\n')}\n`;
  };
  const uploadDemoCsvs = async () => {
    await waitFor(() => Boolean(document.getElementById('bode-files')), 'CSV file input');
    const frequencies = [160, 500, 1000, 1591.549, 3000, 8000, 12000];
    const transfer = new DataTransfer();
    frequencies.forEach((frequency) =>
      transfer.items.add(
        new File([csvTextFor(frequency)], `rc_${frequency.toFixed(0)}.csv`, {
          type: 'text/csv',
        })
      )
    );
    const input = document.getElementById('bode-files');
    input.files = transfer.files;
    input.dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor(
      () => !bsState.discovering && bsState.dataset && bsState.dataset.names.length === 2,
      'channel discovery'
    );
    const setSelect = (id, value) => {
      const element = document.getElementById(id);
      element.value = value;
      element.dispatchEvent(new Event('change', { bubbles: true }));
    };
    setSelect('bode-input-channel', 'Input');
    await waitFor(() => Boolean(document.getElementById('bode-output-channel')), 'output selector');
    setSelect('bode-output-channel', 'Output');
    await waitFor(() => {
      const button = Array.from(document.querySelectorAll('#bode-upload-panel button')).find(
        (item) => item.textContent.includes('Analyze')
      );
      return button && !button.disabled;
    }, 'analyze CSV button enabled');
    Array.from(document.querySelectorAll('#bode-upload-panel button'))
      .find((item) => item.textContent.includes('Analyze'))
      .click();
    await waitFor(
      () =>
        !bsState.busySweep &&
        !bsState.analyzing &&
        bsState.points.length === 7 &&
        Boolean(bsState.experimental),
      'CSV analysis complete'
    );
    return {
      points: bsState.points.length,
      cutoff: bsState.experimental.cutoff_frequency_hz,
      circuit_type: bsState.experimental.circuit_type,
      comparison: bsState.comparison?.overall_status,
      theory: Boolean(bsState.theory?.available),
      suggestions: bsState.experimental.next_measurement_suggestions?.length || 0,
    };
  };
  const setNotes = async (text) => {
    const area = await waitFor(() => document.getElementById('bode-notes'), 'notes textarea');
    area.value = text;
    area.dispatchEvent(new Event('input', { bubbles: true }));
    await waitFor(() => bsState.notes === text, 'notes state update');
    return text;
  };
  const cancelAutosave = () => {
    if (bsState.autosaveTimer) {
      clearTimeout(bsState.autosaveTimer);
      bsState.autosaveTimer = null;
    }
  };
  const saveNow = async () => {
    cancelAutosave();
    const button = Array.from(document.querySelectorAll('#bode-session-panel button')).find(
      (item) => item.textContent.includes('Save now')
    );
    if (button) button.click();
    else await bsSaveSession(true);
    await waitFor(
      () => !bsState.saving && (bsState.saveStatus === 'saved' || bsState.saveStatus === 'conflict' || bsState.saveStatus === 'error'),
      'save finished'
    );
    return snapshot();
  };
  const waitSaved = async () => {
    await waitFor(
      () => !bsState.saving && bsState.saveStatus === 'saved' && bsState.savedRevision > 0,
      'autosave saved'
    );
    return snapshot();
  };
  const snapshot = () => ({
    key: bsState.key,
    revision: bsState.savedRevision,
    savedAt: bsState.savedAt,
    saveStatus: bsState.saveStatus,
    saveError: bsState.saveError,
    conflict: bsState.conflict
      ? {
          current_revision: bsState.conflict.current_revision,
          detail: bsState.conflict.detail,
        }
      : null,
    points: bsState.points.length,
    notes: bsState.notes,
    inputChannel: bsState.inputChannel,
    outputChannel: bsState.outputChannel,
    sourceFiles: (bsState.sourceFiles || []).map((entry) => entry.name),
    channelMetadata: (bsState.channelMetadata || []).length,
    experimental: Boolean(bsState.experimental),
    theory: Boolean(bsState.theory?.available),
    comparison: bsState.comparison?.overall_status || null,
    theoryHidden: Boolean(bsState.theoryHidden),
    circuitType: bsState.experimental?.circuit_type || null,
    anomalous: bsState.experimental?.anomalous_point_count ?? null,
  });
  const addManualPoint = async (frequency, gain, phase, confidence = 0.95) => {
    const setInput = (id, value) => {
      const el = document.getElementById(id);
      el.value = String(value);
      el.dispatchEvent(new Event('input', { bubbles: true }));
    };
    setInput('bode-manual-freq', frequency);
    setInput('bode-manual-gain', gain);
    setInput('bode-manual-phase', phase);
    setInput('bode-manual-confidence', confidence);
    const before = bsState.points.length;
    Array.from(document.querySelectorAll('#bode-manual-panel button'))
      .find((item) => item.textContent.includes('Add measurement point'))
      .click();
    await waitFor(
      () => !bsState.analyzing && bsState.points.length === before + 1,
      'manual point analysis'
    );
    return snapshot();
  };
  const verifyEngineeringDashboard = async () => {
    await waitFor(() => Boolean(bsState.experimental), 'dashboard analysis');
    const text = document.getElementById('bode-dashboard-panel').innerText.toLowerCase();
    const labels = [
      'resonant frequency',
      'quality factor q',
      'passband ripple',
      'stopband attenuation',
      'group delay',
      'gain slope',
      'filter order estimate',
      'measurement uncertainty',
      'phase / gain margin',
      'anomalous points',
      'intelligent next measurement suggestions',
    ];
    for (const label of labels) {
      if (!text.includes(label)) throw new Error(`Dashboard missing ${label}`);
    }
    if (!text.includes('requires validated loop-gain data')) {
      throw new Error('Loop-gain margin guard note missing');
    }
    return { labels, suggestions: bsState.experimental.next_measurement_suggestions?.length || 0 };
  };
  const reportExports = async () => {
    const downloads = [];
    const originalDownload = window.bsDownloadBlob;
    const originalOpen = window.open;
    window.bsDownloadBlob = (blob, filename) => downloads.push({ blob, filename, type: blob.type, size: blob.size });
    window.__phase4Printed = false;
    window.open = () => ({ focus() {}, print() { window.__phase4Printed = true; } });
    const clickExport = async (label) => {
      const button = Array.from(document.querySelectorAll('#bode-session-panel button')).find(
        (item) => item.textContent.includes(label)
      );
      if (!button) throw new Error(`Export button missing: ${label}`);
      button.click();
    };
    try {
      await clickExport('Export CSV');
      await waitFor(() => downloads.some((item) => item.filename.endsWith('.csv')), 'CSV export');
      await clickExport('Export JSON');
      await waitFor(() => downloads.some((item) => item.filename.endsWith('.json')), 'JSON export');
      await clickExport('Print HTML');
      await waitFor(() => window.__phase4Printed === true, 'print HTML action');
      await clickExport('Export PDF');
      await waitFor(() => downloads.some((item) => item.filename.endsWith('.pdf')), 'PDF export');
      const csvEntry = downloads.find((item) => item.filename.endsWith('.csv'));
      const jsonEntry = downloads.find((item) => item.filename.endsWith('.json'));
      const pdfEntry = downloads.find((item) => item.filename.endsWith('.pdf'));
      const csvText = await csvEntry.blob.text();
      const jsonText = await jsonEntry.blob.text();
      const json = JSON.parse(jsonText);
      const pdfBytes = new Uint8Array(await pdfEntry.blob.slice(0, 5).arrayBuffer());
      const pdfHeader = String.fromCharCode(...pdfBytes);
      const htmlBlob = await act(
        'bode-report',
        { format: 'html', state: bsBuildStateSnapshot(), ...bsContextPayload() },
        true
      );
      const htmlText = await htmlBlob.text();
      if (!csvText.includes(bsState.notes) || !csvText.includes('Measurement table')) {
        throw new Error('CSV report content missing notes/measurement table');
      }
      if (!json.measurement_table?.length || !json.engineering_metrics || json.theory_hidden) {
        throw new Error('JSON report structure invalid in Practice');
      }
      if (!json.theory_comparison || !json.next_measurement_suggestions?.length) {
        throw new Error('JSON report missing theory comparison/suggestions');
      }
      if (!json.provenance || json.provenance.raw_csv_stored !== false) {
        throw new Error('JSON report provenance invalid');
      }
      if (!htmlText.includes('window.print()') || !htmlText.includes('data:image/png;base64,')) {
        throw new Error('Printable HTML missing print action or embedded plot');
      }
      if (pdfHeader !== '%PDF-') throw new Error(`PDF header invalid: ${pdfHeader}`);
      return {
        csvSize: csvEntry.size,
        jsonSize: jsonEntry.size,
        pdfSize: pdfEntry.size,
        htmlSize: htmlBlob.size,
        reportTitle: json.experiment_title,
        measurementRows: json.measurement_table.length,
        notesIncluded: json.notes === bsState.notes,
        rawCsvStored: json.provenance.raw_csv_stored,
        theoryHidden: json.theory_hidden,
        downloaded: downloads.map((item) => item.filename),
      };
    } finally {
      window.bsDownloadBlob = originalDownload;
      window.open = originalOpen;
    }
  };
  const createDirtyDraftDuringNetworkFailure = async (text) => {
    await setNotes(text);
    cancelAutosave();
    const originalFetch = window.fetch;
    let failedCalls = 0;
    window.fetch = (...args) => {
      const url = String(args[0] || '');
      if (url.includes('/bode-save/')) {
        failedCalls += 1;
        return Promise.reject(new TypeError('Simulated network failure'));
      }
      return originalFetch(...args);
    };
    try {
      await bsSaveSession(true);
    } finally {
      window.fetch = originalFetch;
    }
    const draft = bsReadLocalDraft();
    if (failedCalls < 1) throw new Error('Network failure was not triggered');
    if (bsState.saveStatus !== 'error') throw new Error(`Expected save error, got ${bsState.saveStatus}`);
    if (bsState.notes !== text) throw new Error('Local notes lost after failed save');
    if (!draft || !draft.dirty || draft.snapshot.notes !== text) {
      throw new Error('Local draft backup missing dirty failed state');
    }
    return {
      failedCalls,
      status: bsState.saveStatus,
      error: bsState.saveError,
      revision: bsState.savedRevision,
      notes: bsState.notes,
      draftDirty: draft.dirty,
      draftNotes: draft.snapshot.notes,
    };
  };
  const saveNoteNow = async (text) => {
    await setNotes(text);
    cancelAutosave();
    await bsSaveSession(true);
    await waitFor(() => !bsState.saving && bsState.saveStatus === 'saved', 'note save');
    return snapshot();
  };
  const attemptConflictSave = async (text) => {
    await setNotes(text);
    cancelAutosave();
    await bsSaveSession(true);
    await waitFor(
      () => !bsState.saving && (bsState.saveStatus === 'conflict' || bsState.saveStatus === 'saved' || bsState.saveStatus === 'error'),
      'conflict save result'
    );
    const draft = bsReadLocalDraft();
    return {
      ...snapshot(),
      draftDirty: Boolean(draft?.dirty),
      draftNotes: draft?.snapshot?.notes || null,
      conflictButtons: Array.from(document.querySelectorAll('#bode-persistence-panel button')).map(
        (button) => button.textContent.trim()
      ),
    };
  };
  const reloadLatestServer = async () => {
    const button = Array.from(document.querySelectorAll('#bode-persistence-panel button')).find(
      (item) => item.textContent.includes('Reload latest server version')
    );
    if (!button) throw new Error('Reload server conflict button missing');
    button.click();
    await waitStudioReady();
    await waitFor(() => bsState.saveStatus === 'saved' && !bsState.saving, 'server reload saved');
    return snapshot();
  };
  const reloadFromServerManually = async (force = true) => {
    await bsLoadSession({ forceServer: force });
    await waitStudioReady();
    return snapshot();
  };
  const openAssignmentById = async (assignmentId) => {
    await goHome();
    await waitFor(() => typeof openAssignment === 'function', 'assignment loader');
    await openAssignment(assignmentId, null, 0);
    await waitFor(
      () => Boolean(currentAssignment) && Boolean(document.querySelector('.assignment-shell')),
      'assignment view'
    );
    await waitFor(() => Boolean(lab), 'assignment active section');
    await sleep(200);
    return {
      assignmentId: currentAssignment.id,
      activeSectionId: currentAssignment.active_section_id,
      activeExperimentId: lab.id,
      title: lab.title,
    };
  };
  const switchAssignmentSection = async (sectionId) => {
    await selectAssignmentSection(sectionId, true);
    await waitFor(
      () =>
        Boolean(currentAssignment) &&
        currentAssignment.active_section_id === sectionId &&
        Boolean(lab),
      'assignment section switched'
    );
    await sleep(250);
    return {
      activeSectionId: currentAssignment.active_section_id,
      activeExperimentId: lab.id,
      title: lab.title,
    };
  };
  const openAssignmentCircuitBode = async () => {
    await clickTab('Circuit & Bode');
    await waitStudioReady();
  };
  const examPolicyState = async () => {
    await waitStudioReady();
    const uploadInput = document.getElementById('bode-files');
    const dashboard = document.getElementById('bode-dashboard-panel')?.innerText || '';
    return {
      csvInputPresent: Boolean(uploadInput),
      uploadPanelText: document.getElementById('bode-upload-panel')?.innerText || '',
      theoryHidden: Boolean(bsState.theoryHidden),
      theory: Boolean(bsState.theory?.available),
      comparison: bsState.comparison,
      dashboardText: dashboard.slice(0, 400),
    };
  };
  const submitStandaloneExam = async () => {
    await clickTab('Report');
    const button = await waitFor(
      () =>
        Array.from(document.querySelectorAll('#content button')).find((item) =>
          item.textContent.includes('Submit exam')
        ),
      'submit exam button'
    );
    button.click();
    await waitFor(
      () => typeof lab !== 'undefined' && lab && Boolean(lab.submitted_at),
      'exam submitted'
    );
    return { submitted: true, submitted_at: lab.submitted_at };
  };
  window.__phase4 = {
    errors: () => window.__phase4UiErrors || [],
    login,
    openLabByTitle,
    openLabById,
    openCircuitBode,
    waitStudioReady,
    uploadDemoCsvs,
    setNotes,
    saveNow,
    waitSaved,
    snapshot,
    addManualPoint,
    verifyEngineeringDashboard,
    reportExports,
    createDirtyDraftDuringNetworkFailure,
    saveNoteNow,
    attemptConflictSave,
    reloadLatestServer,
    reloadFromServerManually,
    openAssignmentById,
    switchAssignmentSection,
    openAssignmentCircuitBode,
    examPolicyState,
    submitStandaloneExam,
  };
  return true;
})()

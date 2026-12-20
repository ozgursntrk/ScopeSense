let currentAssignment = null, assignmentTab = 0, secApprovedNet = null;

async function openAssignment(id, sectionId = null, nextTab = 0) {
 clearTransientState();
 currentAssignment = await api('assignments/' + id + (sectionId ? '/section/' + sectionId : ''));
 lab = currentAssignment.active_section;
 assignmentTab = nextTab;
 tab = 0;
 renderAssignment();
 window.scrollTo(0, 0);
}

async function selectAssignmentSection(secId, keepTab = true) {
 if (!currentAssignment) return;
 const prevTab = tab;
 currentAssignment = await api('assignments/' + currentAssignment.id + '/section/' + secId);
 lab = currentAssignment.active_section;
 tab = keepTab ? prevTab : 0;
 renderAssignment();
}

function renderAssignment() {
 if (typeof recorder !== 'undefined' && recorder?.state === 'recording') recorder.stop();
 const a = currentAssignment;
 if (!a) return home();
 if (user.staff) return renderInstructorAssignment(a);
 renderStudentAssignment(a);
}

function renderStudentAssignment(a) {
 const sec = a.sections.find(s => s.id === a.active_section_id) || a.sections[0];
 const totalDone = a.sections.reduce((acc, s) => acc + (s.done || 0), 0);
 const totalCount = Math.max(1, a.sections.reduce((acc, s) => acc + (s.count || 0), 0));
 const doneSecs = a.sections.filter(s => s.completed).length;
 const tabs = ['Measurements', 'Pre-lab', 'Oscilloscope', 'Circuit & Bode', 'Lab assistant', 'Full lab report'];

 $('main').innerHTML = `
  <button class="text" onclick="currentAssignment=null;home()">← All experiments</button>
  <div class="spread">
   <div>
    <div class="tag">${esc(a.course || 'Multi-section lab')} · ${a.sections.length} sections</div>
    <h1>${esc(a.title)}</h1>
   </div>
   <div class="row">
    ${modeBadge(a)}
    <span class="pill ${a.submitted_at ? 'inside' : ''}">${a.submitted_at ? 'Submitted' : doneSecs + ' / ' + a.sections.length + ' sections complete'}</span>
   </div>
  </div>
  <p>${esc(a.summary)}</p>
  ${isExamLocked(a) ? `<div class="note warn gap"><b>Exam mode active</b> · ${a.policy?.hide_expected ? 'Expected values and reference plots are hidden until results are released. ' : ''}${a.policy?.ai_mode === 'disabled' ? 'AI assistant and hints are disabled.' : `Conceptual hints only (max ${a.policy?.max_hints ?? 1}).`}${a.policy?.max_attempts ? ` Attempt limit: ${a.policy.max_attempts} per item.` : ''}</div>` : ''}
  <div class="stripe"><div id="assignProgress" style="width:${Math.round(100 * totalDone / totalCount)}%"></div></div>
  <div class="mobile-sec-select gap">
   <label>Active section
    <select onchange="selectAssignmentSection(Number(this.value))">
     ${a.sections.map((s, i) => `<option value="${s.id}" ${s.id === a.active_section_id ? 'selected' : ''}>${i + 1}. ${esc(s.title)} (${s.done || 0}/${s.count})</option>`).join('')}
    </select>
   </label>
  </div>
  <div class="assignment-shell gap">
   <aside class="section-nav card" aria-label="Lab sections">
    <div class="tag">Sections</div>
    ${a.sections.map((s, i) => `
     <button type="button" class="sec-item ${s.id === a.active_section_id ? 'active' : ''}" onclick="selectAssignmentSection(${s.id})">
      <div class="spread"><b>${i + 1}. ${esc(s.title)}</b><span id="secPill${s.id}" class="pill ${s.completed ? 'inside' : ''}">${s.done || 0}/${s.count}</span></div>
      <small>${esc(s.figure || '')}${s.source_page ? ' · p. ' + s.source_page : ''}${s.fault ? ' · ' + esc(s.fault) : ''}</small>
     </button>`).join('')}
    <div class="line"></div>
    <button type="button" class="small ${tab === 5 ? '' : 'alt'}" style="width:100%" onclick="tab=5;renderAssignment()">Full lab report →</button>
   </aside>
   <div class="assignment-body">
    <div class="spread">
     <div>
      <div class="tag">Section ${a.sections.indexOf(sec) + 1} of ${a.sections.length}${sec.figure ? ' · ' + esc(sec.figure) : ''}${sec.source_page ? ' · p. ' + sec.source_page : ''}</div>
      <h2>${esc(sec.title)}</h2>
     </div>
     ${lab.simulation?.frequency ? `<span class="pill">${fmt(lab.simulation.frequency)} Hz · ${esc(lab.simulation.output)}</span>` : ''}
    </div>
    <div class="tabs">${tabs.map((n, i) => `<button class="${tab === i ? 'active' : ''}" onclick="tab=${i};renderAssignment()">${n}</button>`).join('')}</div>
    <div id="content"></div>
   </div>
  </div>`;

 if (tab === 5) return renderAssignmentReport(a);
 if (!lab.simulation || (!lab.simulation.wave && !lab.simulation.redacted)) {
  show('<div class="card"><p>This section does not have a simulated reference yet.</p></div>');
  return;
 }
 [measure, prelab, scopePanel, circuitPanel, chat][tab]();
}

function renderAssignmentReport(a) {
 const rows = a.sections.map((s, i) => `<tr><td>${i + 1}. ${esc(s.title)}</td><td>${esc(s.figure || '—')}${s.source_page ? ' (p. ' + s.source_page + ')' : ''}</td><td>${s.done || 0} / ${s.count}</td><td>${esc(s.fault || '—')}</td><td><button class="text small" onclick="selectAssignmentSection(${s.id},false)">Open</button></td></tr>`).join('');
 show(`<div class="cols">
  <div>
   ${section('All sections progress', `<div class="table"><table><tr><th>Section</th><th>Source</th><th>Readings</th><th>Signal</th><th></th></tr>${rows}</table></div>`)}
   ${section('Overall lab discussion & interpretation', `<p>Summarize your findings across all sections, compare measurements with simulation, and discuss errors. Saved automatically when you click Save or download.</p><textarea id="labOverallNotes" rows="8">${esc(a.notes || '')}</textarea><div class="actions"><button onclick="saveAssignmentProgress(false)">Save discussion</button><button class="alt" onclick="saveAssignmentProgress(true)">${a.submitted_at ? 'Submitted' : 'Submit lab'}</button></div>`)}
  </div>
  <div>
   ${section('Unified lab PDF report', `<p>Generates one combined PDF report containing every section's measurements, waveforms, Bode plots, section notes, and your overall discussion.</p><p class="sm">${a.submitted_at ? 'Submitted on ' + new Date(a.submitted_at).toLocaleString() : 'Draft · not submitted yet'}</p><button onclick="downloadAssignmentReport()">Save & download full PDF</button>`)}
   ${section('Current section notes', `<p class="sm">Optional notes specifically for <b>${esc(lab.section_title || lab.title)}</b>.</p><textarea id="notes" rows="4">${esc(lab.notes || '')}</textarea><div class="actions"><button class="alt small" onclick="saveNotes()">Save section notes</button><button class="alt small" onclick="saveNotes(true)">Feedback on section</button></div><p class="wrap" id="feedback"></p>`)}
  </div>
 </div>`);
}

async function saveAssignmentProgress(submit = false) {
 const notes = val('labOverallNotes');
 const r = await api('assignments/' + currentAssignment.id + '/progress', { notes, submit, active_section_id: currentAssignment.active_section_id });
 currentAssignment.notes = r.notes;
 currentAssignment.submitted_at = r.submitted_at;
 toast(submit ? 'Lab submitted.' : 'Discussion saved.');
 if (submit) renderAssignment();
}

async function downloadAssignmentReport() {
 if ($('labOverallNotes')) {
  const notes = val('labOverallNotes');
  const r = await api('assignments/' + currentAssignment.id + '/progress', { notes, active_section_id: currentAssignment.active_section_id });
  currentAssignment.notes = r.notes;
 }
 const blob = await api('assignments/' + currentAssignment.id + '/report', {}, true);
 const url = URL.createObjectURL(blob);
 const link = document.createElement('a');
 link.href = url;
 link.download = 'ScopeSense-Lab-' + currentAssignment.id + '.pdf';
 link.click();
 setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function renderInstructorAssignment(a) {
 const reqSecs = a.sections.filter(s => s.required);
 const readyApproved = reqSecs.filter(s => s.ready && s.approved).length;
 const allReady = reqSecs.length > 0 && readyApproved === reqSecs.length;
 const tabs = ['Sections & review', 'Class results'];

 $('main').innerHTML = `
  <button class="text" onclick="currentAssignment=null;home()">← All experiments</button>
  <div class="spread">
   <div>
    <div class="tag">Instructor · Multi-section lab${a.config?.revision ? ' · Rev ' + a.config.revision : ''}</div>
    <h1>${esc(a.title)}</h1>
   </div>
   <div class="row">
    ${modeBadge(a)}
    <span class="pill ${a.published ? 'inside' : ''}">${a.published ? 'Published' : a.archived ? 'Archived' : 'Draft'}</span>
    <span class="pill">${readyApproved}/${reqSecs.length} required approved</span>
   </div>
  </div>
  ${a.has_sessions ? '<div class="note warn gap">Students have already opened this revision. Any structural or circuit edit will create a new draft revision automatically so original student reports stay intact.</div>' : ''}
  <div class="tabs">${tabs.map((n, i) => `<button class="${assignmentTab === i ? 'active' : ''}" onclick="assignmentTab=${i};renderAssignment()">${n}</button>`).join('')}</div>
  <div id="content"></div>`;

 if (assignmentTab === 1) return renderInstructorAssignmentResults(a);
 renderInstructorAssignmentEditor(a, allReady);
}

function renderInstructorAssignmentResults(a) {
 const rows = (a.class_progress || []).map(s => `<tr><td>${esc(s.name)}</td><td>${s.done} / ${a.count}</td><td>${s.outside}</td><td>${s.hints}${s.help_log?.length ? ' <details><summary>Log</summary>' + list(s.help_log.map(e => e.kind + ': ' + e.detail)) + '</details>' : ''}</td><td>${s.submitted_at ? new Date(s.submitted_at).toLocaleString() : 'In progress'}</td></tr>`).join('');
 const secRows = a.sections.map((s, i) => `<tr><td>${i + 1}. ${esc(s.title)}</td><td>${s.stats?.students?.length || 0}</td><td>${s.stats?.hints || 0}</td><td>${s.approved ? '<span class="inside">Approved</span>' : '<span class="borderline">Pending</span>'}</td></tr>`).join('');
 const releaseBtn = a.mode === 'exam' ? `<div class="actions"><button class="${a.policy?.results_released ? 'alt' : ''}" onclick="toggleAssignmentRelease(${!a.policy?.results_released})">${a.policy?.results_released ? 'Lock exam results' : 'Release exam results to students'}</button></div>` : '';
 show(`<div class="cols">
  <div>${section('Student progress & help audit', `${releaseBtn}<div class="table gap"><table><tr><th>Student</th><th>Readings</th><th>Outside</th><th>Help</th><th>Status</th></tr>${rows || '<tr><td colspan="5">No student activity yet.</td></tr>'}</table></div>`)}</div>
  <div>${section('Section overview', `<div class="table"><table><tr><th>Section</th><th>Students</th><th>Help</th><th>Approval</th></tr>${secRows}</table></div>`)}</div>
 </div>`);
}

async function toggleAssignmentRelease(released) {
 currentAssignment = await api('assignments/' + currentAssignment.id + '/release', { released });
 lab = currentAssignment.active_section;
 renderAssignment();
 toast(released ? 'Exam results released to students.' : 'Exam results locked.');
}

function renderInstructorAssignmentEditor(a, allReady) {
 const sec = a.active_section;
 const cfg = sec.config || {};
 const secListHtml = a.sections.map((s, i) => `
  <div class="sec-manage-row ${s.id === a.active_section_id ? 'active' : ''}">
   <div class="row">
    <input type="checkbox" class="split-pick" value="${s.id}" aria-label="Select ${esc(s.title)} to split">
    <button type="button" class="text grow" style="text-align:left;justify-content:flex-start" onclick="selectAssignmentSection(${s.id})">
     <span><b>${i + 1}. ${esc(s.title)}</b><br><small>${esc(s.figure || '')}${s.source_page ? ' · p. ' + s.source_page : ''}${s.required ? '' : ' · Optional'}</small></span>
    </button>
    <span class="pill ${s.approved ? 'inside' : !s.ready ? 'outside' : 'borderline'}">${s.approved ? 'Approved' : !s.ready ? 'Incomplete' : 'Review'}</span>
   </div>
   ${s.incomplete_reason ? `<div class="note warn sm">${esc(s.incomplete_reason)}</div>` : ''}
   <div class="actions" style="margin-top:6px">
    <button type="button" class="alt small" ${i === 0 ? 'disabled' : ''} onclick="moveSection(${s.id},-1)">↑</button>
    <button type="button" class="alt small" ${i === a.sections.length - 1 ? 'disabled' : ''} onclick="moveSection(${s.id},1)">↓</button>
    ${s.ready ? `<button type="button" class="alt small" onclick="toggleSectionApprove(${s.id},${!s.approved})">${s.approved ? 'Unapprove' : 'Approve'}</button>` : ''}
    ${i > 0 && a.sections[i - 1].ready ? `<button type="button" class="alt small" onclick="mergeWithPrev(${a.sections[i - 1].id},${s.id})">Merge ↑</button>` : ''}
    ${a.sections.length > 1 ? `<button type="button" class="alt small" onclick="deleteSection(${s.id})">Delete</button>` : ''}
   </div>
  </div>`).join('');

 show(`
  <div class="card">
   <div class="pair">
    ${field('Lab title', 'assignTitle', a.title)}
    ${field('Course', 'assignCourse', a.config?.course || '')}
   </div>
   <label>Lab overview<textarea id="assignSummary" rows="2">${esc(a.summary)}</textarea></label>
   <details ${a.mode === 'exam' ? 'open' : ''}><summary>Assessment mode & AI policy (${esc(a.mode || 'practice')})</summary>
    <div class="gap">${policyEditorHtml('assignPol', a.mode || 'practice', a.policy || {})}</div>
   </details>
   <div class="actions">
    <button class="alt" onclick="saveAssignmentMeta()">Save lab & mode</button>
    <button ${allReady ? '' : 'disabled'} onclick="publishCurrentAssignment()">Publish whole lab</button>
    ${a.mode === 'exam' && a.published ? `<button class="alt" onclick="toggleAssignmentRelease(${!a.policy?.results_released})">${a.policy?.results_released ? 'Lock results' : 'Release results'}</button>` : ''}
    ${a.published ? '<button class="alt" onclick="archiveCurrentAssignment()">Archive lab</button>' : ''}
   </div>
  </div>
  <div class="assignment-shell gap">
   <aside class="section-nav card">
    <div class="spread"><div class="tag">Sections (${a.sections.length})</div><button type="button" class="text small" onclick="addBlankSection()">＋ Add</button></div>
    <div class="gap">${secListHtml}</div>
    <div class="line"></div>
    <div class="sm">Select sections with checkboxes to split into an independent lab:</div>
    ${field('New split lab title (optional)', 'splitTitle', '')}
    <button type="button" class="alt small" onclick="splitSelectedSections()">Split selected into new lab</button>
   </aside>
   <div class="assignment-body">
    ${section('Edit section · ' + esc(sec.section_title || sec.title), `
     <div class="pair">
      ${field('Section title', 'secTitle', sec.section_title || sec.title)}
      ${field('Figure label', 'secFigure', sec.figure || '')}
      ${field('Source page', 'secPage', sec.source_page ?? '', 'number', 'min="1" max="500"')}
      <label class="row" style="align-self:end"><input type="checkbox" id="secRequired" ${sec.required ? 'checked' : ''}>Required to publish</label>
     </div>
     <label>Section overview<textarea id="secSummary" rows="2">${esc(sec.summary || '')}</textarea></label>
     <label>Component netlist<textarea rows="6" class="code" id="net">${esc(sec.netlist || '')}</textarea></label>
     <div class="pair">${field('AC source', 'src', cfg.source || 'V1')}${field('Output node', 'out', cfg.output || 'out')}${field('Drive frequency (Hz)', 'frequency', cfg.frequency ?? 1000)}${field('Peak amplitude (V)', 'amp', cfg.amplitude ?? 1)}</div>
     <label>Transient waveform<select id="shape">${['sine', 'square', 'triangle'].map(w => '<option ' + (cfg.waveform === w ? 'selected' : '') + '>' + w + '</option>').join('')}</select></label>
     <button type="button" onclick="simulateSection()">Run ngspice & redraw</button>
     <div id="drawing" class="schematic"></div>
     <div id="simres"></div>
     <div id="simplot"></div>
     <div class="line"></div>
     <h3>Measurements</h3>
     <div class="formrow sm"><b>Label</b><b>Metric</b><b>± %</b><b>± abs.</b><b>f (Hz)</b></div>
     <div id="fields"></div>
     <button type="button" class="text" onclick="addField()">＋ Add reading</button>
     <div class="line"></div>
     <h3>Pre-lab questions</h3>
     <div id="questions"></div>
     <button type="button" class="text" onclick="addQuestion()">＋ Add question</button>
     <div class="line"></div>
     <label class="row"><input type="checkbox" id="secConfirmed" ${sec.approved ? 'checked' : ''}>I reviewed this section's wiring, schematic, and simulation.</label>
     <div class="actions">
      <button type="button" onclick="saveCurrentSection(true)">Save & approve section</button>
      <button type="button" class="alt" onclick="saveCurrentSection(false)">Save section draft</button>
     </div>
    `)}
   </div>
  </div>`);

 draft = structuredClone(sec);
 for (const r of sec.readings || [{ metric: 'vpp', label: 'Output swing' }]) addField(r);
 for (const q of sec.questions || []) addQuestion(q);
 if (sec.svg && sec.simulation?.wave) {
  renderSectionSim(sec);
 } else {
  secApprovedNet = null;
 }
}

function renderSectionSim(d) {
 $('drawing').innerHTML = d.svg + '<small>Equal node names are connected.</small>';
 $('simres').innerHTML = tiles(d.simulation, ['dc', 'vpp', 'gain', 'phase']) + eeSummaryHtml(d.simulation);
 $('simplot').innerHTML = '<div class="gap">' + screen('test', 'Simulation', 'Input') + '</div>';
 plot('test', d.simulation.wave, d.simulation.drive || []);
 secApprovedNet = JSON.stringify(netData());
}

async function simulateSection() {
 const data = netData();
 const d = await api('studio/simulate', data);
 if (JSON.stringify(data) === JSON.stringify(netData())) renderSectionSim(d);
}

async function saveCurrentSection(approve) {
 const nd = netData();
 if (approve && secApprovedNet !== JSON.stringify(nd)) {
  throw Error('Run ngspice & redraw on the current netlist before approving.');
 }
 const readings = Array.from($('fields').children, row => {
  const [label, metric, tolerance, absolute, frequency] = [...row.querySelectorAll('input,select')].map(e => e.value);
  return { label, metric, tolerance, absolute, frequency, setting: Number(row.dataset.setting) || 0 };
 });
 const questions = Array.from($('questions').children, row =>
  Object.fromEntries([...row.querySelectorAll('input')].map(e => [e.dataset.key, e.value]))
 );
 const res = await api('assignments/' + currentAssignment.id + '/section-save', {
  section_id: currentAssignment.active_section_id,
  title: val('secTitle'),
  figure: val('secFigure'),
  source_page: val('secPage') ? Number(val('secPage')) : null,
  required: $('secRequired').checked,
  summary: val('secSummary'),
  ...nd,
  readings,
  questions,
  approved: approve,
  confirmed: $('secConfirmed').checked,
  allow_incomplete: !approve,
 });
 currentAssignment = res;
 lab = res.active_section;
 renderAssignment();
 toast(res.cloned ? 'Saved as a new draft revision (Rev ' + (res.config?.revision || 2) + ').' : approve ? 'Section saved and approved.' : 'Section draft saved.');
}

async function saveAssignmentMeta() {
 const res = await api('assignments/' + currentAssignment.id + '/update', {
  title: val('assignTitle'),
  course: val('assignCourse'),
  summary: val('assignSummary'),
  ...readPolicyEditor('assignPol'),
 });
 currentAssignment = res;
 lab = res.active_section;
 renderAssignment();
 toast(res.cloned ? 'Created new draft revision.' : 'Lab info saved.');
}

async function moveSection(secId, delta) {
 const ids = currentAssignment.sections.map(s => s.id);
 const idx = ids.indexOf(secId);
 const next = idx + delta;
 if (idx < 0 || next < 0 || next >= ids.length) return;
 [ids[idx], ids[next]] = [ids[next], ids[idx]];
 currentAssignment = await api('assignments/' + currentAssignment.id + '/update', { order: ids });
 lab = currentAssignment.active_section;
 renderAssignment();
}

async function toggleSectionApprove(secId, approved) {
 currentAssignment = await api('assignments/' + currentAssignment.id + '/section-approve', { section_id: secId, approved });
 lab = currentAssignment.active_section;
 renderAssignment();
 toast(approved ? 'Section approved.' : 'Section approval cleared.');
}

async function deleteSection(secId) {
 if (!confirm('Delete this section from the lab?')) return;
 currentAssignment = await api('assignments/' + currentAssignment.id + '/update', { remove_ids: [secId] });
 lab = currentAssignment.active_section;
 renderAssignment();
 toast('Section removed.');
}

async function mergeWithPrev(targetId, sourceId) {
 if (!confirm('Merge this section\'s readings and questions into the previous section?')) return;
 currentAssignment = await api('assignments/' + currentAssignment.id + '/merge-sections', { target_section_id: targetId, source_section_id: sourceId });
 lab = currentAssignment.active_section;
 renderAssignment();
 toast('Sections merged.');
}

async function splitSelectedSections() {
 const ids = Array.from(document.querySelectorAll('.split-pick:checked')).map(el => Number(el.value));
 if (!ids.length) return toast('Check one or more sections to split into a new lab.');
 const res = await api('assignments/' + currentAssignment.id + '/split', { section_ids: ids, title: val('splitTitle') });
 currentAssignment = res.assignment;
 lab = currentAssignment.active_section;
 renderAssignment();
 toast('Split into new lab: ' + res.split_lab.title);
}

async function addBlankSection() {
 currentAssignment = await api('assignments/' + currentAssignment.id + '/update', {
  add_section: {
   title: 'Section ' + (currentAssignment.sections.length + 1),
   netlist: 'V1 in 0 0\nR1 in out 1k\nC1 out 0 100n',
   config: { source: 'V1', output: 'out', frequency: 1000, amplitude: 1, waveform: 'sine' },
   readings: [{ metric: 'vpp', label: 'Output swing', tolerance: 5 }],
  },
 });
 lab = currentAssignment.active_section;
 renderAssignment();
 toast('Section added.');
}

async function publishCurrentAssignment() {
 currentAssignment = await api('assignments/' + currentAssignment.id + '/publish', {});
 lab = currentAssignment.active_section;
 renderAssignment();
 toast('Published whole lab to student workspace.');
}

async function archiveCurrentAssignment() {
 if (!confirm('Hide this lab from new students? Existing student reports and readings are preserved.')) return;
 await api('assignments/' + currentAssignment.id + '/archive', {});
 currentAssignment = null;
 home();
 toast('Lab archived.');
}

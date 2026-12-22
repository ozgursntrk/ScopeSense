// The lab record next to the circuit: questions before you build, readings you type and get checked,
// and the report. The same three sheets serve Practice and Exam. In an exam the server keeps every
// expected value to itself, and this page can only show what was saved.

import { photo } from './check.js';
import { call, el, esc, nice, notify } from './net.js';

const UNIT = { vpp: 'Vpp', rms: 'V', offset: 'V', dc: 'V', gain: 'dB', phase: '°', frequency: 'Hz' };
const num = (v, unit) => (v === null || v === undefined ? '' : unit === 'Hz' ? nice(v, 'Hz') : `${+Number(v).toPrecision(3)} ${unit}`.replace(' °', '°'));

// Practice counts the readings that are right. An exam only says what is saved.
export const reached = (c) => c.right ?? c.done;

export class Record {
  constructor(view) { this.view = view; this.meta = view.meta; this.shelf = view.shelf; this.exam = view.exam; }

  async load() {
    if (this.data) return this.data;
    const { shelf, meta } = this;
    if (shelf.assignment) {
      const d = await call(`assignments/${shelf.assignment}/section/${meta.section}`);
      this.data = { ...d.active_section, sent: d.submitted_at };
    } else {
      const d = await call(`labs/${meta.id}`);
      this.data = { ...d, sent: d.submitted_at };
    }
    this.closed = this.shelf.mode === 'exam' && !!this.data.sent;
    return this.data;
  }

  act(action, body = {}) { return call(`labs/${this.meta.id}/${action}`, body); }

  get attempts() { return this.data.policy?.max_attempts || 0; }

  count() { // keeps the tabs and the home screen in step
    this.meta.done = Object.keys(this.data.values).length;
    this.meta.right = this.exam ? null : Object.values(this.data.values).filter((v) => v.status === 'inside').length;
    this.view.onProgress?.();
  }
}

const busy = async (button, run) => {
  button.disabled = true;
  try { return await run(); } catch (e) { notify(e.message); return null; } finally { button.disabled = false; }
};

// ---- readings

export async function measureSheet(view, host) {
  const record = view.record, d = await record.load(), exam = record.exam, t = view.tutor;
  host.innerHTML = `<header><h2>Your readings</h2><p class="score"></p></header>${view.lab.generator ? `<p class="drive">${esc(view.lab.generator)}</p>` : ''}<ol class="rows"></ol>`;
  const list = host.querySelector('.rows');
  const score = () => { const n = Object.keys(d.values).length, right = Object.values(d.values).filter((v) => v.status === 'inside').length; host.querySelector('.score').textContent = exam ? `${n} of ${d.readings.length} saved` : `${right} of ${d.readings.length} right`; };
  const result = (li, v, i) => {
    const p = li.querySelector('.result'), f = d.readings[i], u = UNIT[f.metric];
    li.dataset.state = v ? (v.status === 'recorded' ? 'saved' : v.status === 'inside' ? 'right' : v.status === 'borderline' ? 'close' : 'wrong') : '';
    if (!v) { p.textContent = ''; return; }
    if (v.status === 'recorded') p.textContent = `Saved. ${record.attempts ? `Attempt ${v.attempts} of ${record.attempts}.` : ''}`;
    else if (v.status === 'inside') p.textContent = `Right. Expected ${num(f.expected, u)}${v.error > 0.05 ? `, you are ${v.error < 1 ? v.error.toFixed(1) : Math.round(v.error)}% off` : ''}.`;
    else if (record.closed) p.textContent = `Expected ${num(f.expected, u)}.`;
    else p.textContent = v.meaning || (v.status === 'borderline' ? `Close, but not within ${f.tolerance}%.` : 'Does not fit yet.');
  };
  d.readings.forEach((f, i) => {
    const li = el(`<li><label for="read${i}">${esc(f.label)}</label><span class="field"><input id="read${i}" inputmode="decimal" autocomplete="off" ${record.closed ? 'disabled' : ''}><b>${UNIT[f.metric]}</b></span>
      <button type="button" ${record.closed ? 'disabled' : ''}>${exam ? 'Save' : 'Check'}</button><p class="result" role="status"></p></li>`);
    const input = li.querySelector('input'), b = li.querySelector('button');
    if (d.values[i]) input.value = +Number(d.values[i].value).toPrecision(5);
    result(li, d.values[i], i);
    const send = () => busy(b, async () => {
      const typed = input.value.trim();
      if (!typed) { notify('Type what you measured, like 1.69.'); input.focus(); return; }
      let r = await record.act('measure', { idx: i, value: typed });
      d.values[i] = r;
      if (exam) {
        t.say(`${f.label} is saved.${record.attempts && r.attempts >= record.attempts ? ' That was your last attempt for this one.' : ''}`, { quiet: true, chips: [] });
      } else if (r.status === 'inside') {
        view.log.push({ kind: 'reading', main: i === view.lab.reading, verdict: 'confirmed', title: f.label, reading: r.value, unit: UNIT[f.metric], settings: { ...view.settings() } });
        await view.proves?.(i, r);
      } else {
        const m = await call(`tutor/${view.key}/meaning`, { idx: i, value: typed }).catch(() => null);
        if (m?.say) { r = d.values[i] = { ...r, meaning: m.say }; t.say(m.say, { clip: m.clips?.say, chips: view.chips() }); }
        view.log.push({ kind: 'reading', main: i === view.lab.reading, verdict: /^That looks like/.test(m?.say) ? 'elsewhere' : 'off', title: m?.title || f.label, reading: r.value, unit: UNIT[f.metric], settings: { ...view.settings() } });
      }
      result(li, r, i); score(); record.count();
      if (!exam && r.status === 'inside') list.children[d.readings.findIndex((_, k) => d.values[k]?.status !== 'inside')]?.querySelector('input').focus({ preventScroll: false });
    });
    b.onclick = send;
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
    list.append(li);
  });
  score();
  const fill = (found) => { // numbers from a photo or a file go to the rows they belong to
    let n = 0;
    d.readings.forEach((f, i) => {
      if (f.setting || f.frequency || found[f.metric] === undefined || found[f.metric] === null) return;
      list.children[i].querySelector('input').value = +Number(found[f.metric]).toPrecision(3); n++;
    });
    t.say(n ? `I filled in ${n} ${n === 1 ? 'row' : 'rows'}. Look at them, then check each one.` : 'None of these rows asks for a number from that picture.', { quiet: true });
    if (n) list.querySelector('input').focus();
  };
  view.fillReadings = fill;
  if (view.noted) { // a number the student brought from the practice scope
    const [where, value] = view.noted, row = typeof where === 'number' ? where : d.readings.findIndex((f) => f.metric === where && !f.setting && !f.frequency);
    view.noted = null;
    if (row >= 0) { const input = list.children[row].querySelector('input'); input.value = value; input.focus(); }
  }
  return { fill };
}

export function measureTray(view) {
  const { exam, record } = view, t = el('<div class="deskbar"></div>'), d = record.data;
  const add = (id, label, run, main) => { const b = el(`<button type="button" data-do="${id}" ${main ? 'class="main"' : ''}>${label}</button>`); b.onclick = () => run(b); t.append(b); return b; };
  if (exam) {
    t.append(el(`<p>${record.closed ? 'You handed this in. The values can no longer change.' : `Build it, measure it, type it. ${record.attempts ? `${record.attempts} attempts for each reading.` : ''}`}</p>`));
    if (!d.policy.allow_photo_metrics || record.closed) return t;
  } else {
    if (view.hasScope) add('scope', 'Measure on the practice scope', () => view.go('scope'), true);
    const show = add('expected', 'Show expected values', () => {
      const on = view.node.classList.toggle('answers');
      show.textContent = on ? 'Hide expected values' : 'Show expected values';
      if (on) d.readings.forEach((f, i) => { const p = view.sheet.querySelectorAll('.rows li')[i]; p.dataset.expected = num(f.expected, UNIT[f.metric]); });
    });
  }
  if (record.closed) return t;
  if (!exam) add('photo', 'Use a photo', () => photo(view, (vpp, more) => view.fillReadings({ vpp, frequency: more?.frequency })));
  add('csv', 'Use a scope file (CSV)', () => csv(view));
  return t;
}

function csv(view) {
  const pick = el('<input type="file" accept=".csv,text/csv" hidden>');
  document.body.append(pick);
  pick.addEventListener('cancel', () => pick.remove());
  pick.onchange = async () => {
    const file = pick.files[0];
    pick.remove();
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    view.tutor.think('Reading your scope file');
    let a;
    try { a = await call(`labs/${view.meta.id}/csv`, form); } catch (e) { view.tutor.say(e.message, { quiet: true }); return; }
    const m = a.metrics || {};
    view.fillReadings(m);
    if (a.label) view.tutor.say(a.label === 'Normal' ? 'The file looks healthy. I filled in what I could read.' : `The file is read. It looks like this: ${a.label.toLowerCase()}. ${a.advice?.[0] || ''}`, { chips: view.chips() });
  };
  pick.click();
}

// ---- questions before the lab

export async function prelabSheet(view, host) {
  const record = view.record, d = await record.load(), exam = record.exam, t = view.tutor, thoughts = d.config?.discussion || [];
  host.innerHTML = `<header><h2>${exam ? 'Questions' : 'Before you build it'}</h2></header><ol class="rows questions"></ol>${thoughts.length ? `<section class="think"><h3>Think about it in the lab</h3><ul>${thoughts.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></section>` : ''}`;
  const list = host.querySelector('.rows'), most = exam ? Math.min(d.policy.max_hints, 2) : 3;
  d.questions.forEach((q, i) => {
    const li = el(`<li><label for="q${i}">${esc(q.text)}</label><span class="field"><input id="q${i}" inputmode="decimal" autocomplete="off" ${record.closed ? 'disabled' : ''}><b>${esc(q.unit || '')}</b></span>
      <button type="button" data-send ${record.closed ? 'disabled' : ''}>${exam ? 'Save' : 'Check'}</button><button type="button" data-hint>Hint</button><div class="result" role="status"></div></li>`);
    const input = li.querySelector('input'), hint = li.querySelector('[data-hint]'), out = li.querySelector('.result');
    const paint = () => {
      const p = d.progress[i] || {}, level = p.level || 0, tried = p.value !== undefined && p.value !== null;
      li.dataset.state = exam ? (tried ? 'saved' : '') : p.correct ? 'right' : tried ? 'wrong' : '';
      out.innerHTML = `${tried ? `<p>${exam ? `Saved.${record.attempts ? ` Attempt ${p.attempts} of ${record.attempts}.` : ''}` : p.correct ? 'Right.' : 'Not yet. Try again, or take a hint.'}</p>` : ''}${(p.help || []).map((h, k) => `<p class="helped"><b>${k === 2 ? 'Solution' : `Hint ${k + 1}`}</b> ${esc(h)}</p>`).join('')}`;
      hint.textContent = level === 0 ? 'Hint' : level === 1 ? 'Another hint' : 'Show the solution';
      hint.hidden = record.closed || most <= level || (!exam && (p.correct || !tried));
    };
    if (d.progress[i]?.value !== undefined && d.progress[i]?.value !== null) input.value = d.progress[i].value;
    const act = (b, action) => busy(b, async () => {
      if (action === 'answer' && !input.value.trim()) { input.focus(); return; }
      d.progress[i] = await record.act(action, { idx: i, value: input.value });
      paint();
      if (action === 'answer' && !exam) t.say(d.progress[i].correct ? 'Right. You are ready to build it.' : 'Not yet. Try again, or take a hint.', { quiet: true });
    });
    li.querySelector('[data-send]').onclick = (e) => act(e.target, 'answer');
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); act(li.querySelector('[data-send]'), 'answer'); } });
    hint.onclick = () => act(hint, 'hint');
    paint();
    list.append(li);
  });
}

// ---- the report

export async function reportSheet(view, host) {
  const record = view.record, d = await record.load(), { shelf, exam } = view;
  const total = shelf.circuits.reduce((a, c) => ({ done: a.done + reached(c), count: a.count + c.count }), { done: 0, count: 0 });
  host.innerHTML = `<header><h2>${exam ? 'Hand it in' : 'Your report'}</h2><p class="score">${total.done} of ${total.count} ${exam ? 'saved' : 'right'}</p></header>
    <ul class="parts">${shelf.circuits.map((c) => `<li class="${c.count && reached(c) >= c.count ? 'yes' : ''}"><a href="#/${shelf.id}/${c.n}/measure">${esc(c.title)}</a><span>${c.count ? `${reached(c)} of ${c.count}` : 'nothing to measure'}</span></li>`).join('')}</ul>
    <label class="notes" for="notes">${exam ? 'Anything your instructor should know' : 'What did you find'}${shelf.circuits.length > 1 ? `${exam ? ' about' : ' in'} “${esc(view.meta.title)}”` : ''}?${exam ? '' : ' Where were you furthest off, and why?'}</label>
    <textarea id="notes" rows="4" maxlength="5000" ${record.closed ? 'disabled' : ''}>${esc(d.notes)}</textarea><p class="feedback" role="status"></p>`;
  const text = host.querySelector('textarea');
  let timer;
  const save = async () => { clearTimeout(timer); if (record.closed || text.value.trim() === (d.notes || '').trim()) return; d.notes = text.value; await record.act('notes', { text: text.value }).catch((e) => notify(e.message)); host.querySelector('.feedback').textContent = 'Saved.'; };
  text.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(save, 1200); });
  text.addEventListener('change', save);
  view.saveNotes = save;
}

export function reportTray(view) {
  const { exam, record, shelf } = view, t = el('<div class="deskbar"></div>'), sent = record.data.sent;
  const add = (id, label, run, main) => { const b = el(`<button type="button" data-do="${id}" ${main ? 'class="main"' : ''}>${label}</button>`); b.onclick = () => run(b); t.append(b); return b; };
  if (exam) {
    if (sent) t.append(el(`<p>Handed in on ${new Date(sent).toLocaleString('en-GB', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' })}. Your instructor releases the results.</p>`));
    else add('submit', 'Hand in the exam', () => handIn(view), true);
  }
  add('pdf', 'Download the report (PDF)', (b) => busy(b, async () => {
    await view.saveNotes?.();
    const file = await call(shelf.assignment ? `assignments/${shelf.assignment}/report` : `labs/${view.meta.id}/report`, {});
    const a = el(`<a download="${esc(shelf.title.replace(/[^\w ]+/g, ''))}.pdf"></a>`);
    a.href = URL.createObjectURL(file);
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  }), !exam);
  if (exam || record.closed) return t;
  add('feedback', 'Give me feedback on my text', (b) => busy(b, async () => {
    const text = view.sheet.querySelector('textarea').value.trim();
    if (!text) { notify('Write a sentence or two first.'); return; }
    view.tutor.think('Reading what you wrote');
    const r = await record.act('feedback', { text });
    view.sheet.querySelector('.feedback').textContent = r.answer;
    view.tutor.say('My notes are under your text.', { quiet: true, source: r.source });
  }));
  if (view.taught) {
    add('viva', 'Lab viva for two', () => view.startViva());
    add('oral', 'Explain it alone', () => view.startOral());
    add('card', 'My lab card', () => view.showCard());
  }
  return t;
}

function handIn(view) {
  const { shelf } = view, left = shelf.circuits.reduce((a, c) => a + c.count - c.done, 0);
  const box = el(`<dialog class="ask" aria-label="Hand in the exam"><h2>Hand in the exam?</h2><p>${left ? `${left} ${left === 1 ? 'reading is' : 'readings are'} still empty. ` : 'Every reading is filled in. '}After this you can't change anything.</p>
    <div><button type="button" data-no>Keep working</button><button type="button" class="main" data-yes>Hand it in</button></div></dialog>`);
  document.body.append(box); box.showModal();
  box.addEventListener('close', () => box.remove());
  box.querySelector('[data-no]').onclick = () => box.close();
  box.querySelector('[data-yes]').onclick = (e) => busy(e.target, async () => {
    await view.saveNotes?.();
    const r = shelf.assignment ? await call(`assignments/${shelf.assignment}/progress`, { submit: true }) : await view.record.act('submit');
    box.close();
    shelf.submitted_at = r.submitted_at;
    view.onHandIn();
  });
}

export { UNIT };

// The exam builder: say what you want or pick circuits, change the values, look at the answers, give it.

import { call, el, esc, nice, notify } from './net.js';
import { Paper } from './paper.js';

const BIN = '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>';
const SCALE = { p: 1e-12, n: 1e-9, u: 1e-6, µ: 1e-6, m: 1e-3, k: 1e3, K: 1e3, M: 1e6 };
const typed = (text) => { // "4.7k", "22 µF" or "330"
  const m = String(text).replace(',', '.').trim().match(/^(\d*\.?\d+(?:e-?\d+)?)\s*([pnuµmkKM]?)\s*(?:Ω|ohms?|F|Hz|V)?$/i);
  return m ? +(Number(m[1]) * (SCALE[m[2]] || 1)).toPrecision(6) : NaN;
};

export class ExamBuilder {
  constructor(view, done) { this.view = view; this.done = done; this.chosen = []; }

  async open() {
    this.labs = (await call('teach/exam')).labs;
    this.view.className = 'builder';
    this.view.innerHTML = `<header><h1>New exam</h1><button type="button" data-back>Back to your course</button></header>
      <section class="pick" aria-label="Circuits to choose from"><form class="wish"><label for="wish">Describe it, and I pick the circuits</label><div><input id="wish" autocomplete="off" placeholder="Four circuits, rectifiers and one amplifier"><button type="submit" class="main">Pick</button></div><p role="status"></p></form>
        ${this.labs.map((l) => `<fieldset><legend>${esc(l.lab)}</legend>${l.circuits.map((c) => `<label><input type="checkbox" value="${c.id}"><span>${esc(c.title)}</span></label>`).join('')}</fieldset>`).join('')}</section>
      <section class="paper-exam" aria-label="The exam"><input class="title" aria-label="Title of the exam" value="Lab exam" maxlength="80"><ol></ol><p class="empty">Pick circuits on the left. Each one gets new part values, so nobody can copy the numbers from practice.</p></section>
      <footer><label>Attempts for each reading<input name="attempts" type="number" min="1" max="20" value="3"></label><label>Hints for each question<input name="hints" type="number" min="0" max="2" value="1"></label><p></p><button type="button" class="main" data-give disabled>Give this exam</button></footer>`;
    this.list = this.view.querySelector('ol');
    this.view.querySelector('[data-back]').onclick = () => this.done();
    this.view.querySelectorAll('.pick [type=checkbox]').forEach((c) => { c.onchange = () => (c.checked ? this.add(Number(c.value)) : this.drop(Number(c.value))); });
    this.view.querySelector('.wish').onsubmit = (e) => { e.preventDefault(); this.wish(e.target); };
    this.view.querySelector('[data-give]').onclick = (e) => this.give(e.target);
    this.count();
  }

  async wish(form) {
    const b = form.querySelector('button'), says = form.querySelector('p');
    b.disabled = true; says.textContent = 'Choosing circuits';
    try {
      const r = await call('teach/exam/propose', { text: form.querySelector('input').value });
      [...this.chosen].forEach((c) => this.drop(c.id));
      this.view.querySelector('.title').value = r.title;
      this.view.querySelector('[name=attempts]').value = r.attempts; this.view.querySelector('[name=hints]').value = r.hints;
      says.textContent = `${r.why}${r.source === 'Built in' ? '' : ` Chosen by ${r.source}.`}`;
      await Promise.all(r.circuits.map((id) => this.add(id)));
    } catch (e) { says.textContent = e.message; }
    b.disabled = false;
  }

  tick(id, on) { const c = this.view.querySelector(`.pick [value="${id}"]`); if (c) c.checked = on; }

  async add(id) {
    if (this.chosen.some((c) => c.id === id)) return;
    const li = el('<li aria-busy="true"><div class="picture"></div><div class="body"><p>Trying new values in ngspice</p></div></li>'), item = { id, li };
    this.chosen.push(item); this.tick(id, true); this.list.append(li); this.count();
    let got;
    try { got = await call('teach/exam/shuffle', { id }); } catch { got = await call('teach/exam/preview', { id }).catch((e) => { notify(e.message); return null; }); }
    if (!this.chosen.includes(item)) return;
    if (got) this.fill(item, got); else this.drop(id);
  }

  drop(id) {
    this.chosen.find((c) => c.id === id)?.li.remove();
    this.chosen = this.chosen.filter((c) => c.id !== id);
    this.tick(id, false); this.count();
  }

  count() {
    const n = this.chosen.length, readings = this.chosen.reduce((a, c) => a + (c.expected?.length || 0), 0);
    this.view.querySelector('.empty').hidden = n > 0;
    this.view.querySelector('footer p').textContent = n ? `${n} ${n === 1 ? 'circuit' : 'circuits'}, ${readings} readings` : '';
    this.view.querySelector('[data-give]').disabled = !n || this.chosen.some((c) => !c.values);
  }

  fill(item, got) {
    const { li } = item;
    item.values = Object.fromEntries(got.parts.map((p) => [p.id, p.value])); item.expected = got.expected;
    li.removeAttribute('aria-busy');
    li.innerHTML = `<div class="picture"></div><div class="body"><h3>${esc(got.title)}</h3>
      <form>${got.parts.map((p) => `<label>${esc(p.label)}<input data-part="${p.id}" value="${esc(p.shown)}" autocomplete="off"></label>`).join('')}<button type="button" data-new>New values</button></form>
      <p class="answers">${got.expected.map((r) => `<span>${esc(r.label)} <b>${r.unit === 'Hz' ? nice(r.value, 'Hz') : `${r.value} ${r.unit}`.replace(' °', '°')}</b></span>`).join('')}</p>
      ${got.same ? '<p class="warn">Same values as in practice, so practice on this circuit closes until the exam is handed in.</p>' : ''}</div>
      <button type="button" class="icon" aria-label="Take ${esc(got.title)} out">${BIN}</button>`;
    Paper.picture(li.querySelector('.picture'), got.card);
    li.querySelector('.icon').onclick = () => this.drop(item.id);
    li.querySelector('[data-new]').onclick = (e) => this.renew(item, e.target, 'shuffle', { id: item.id });
    li.querySelectorAll('[data-part]').forEach((i) => {
      i.onchange = () => {
        const v = typed(i.value);
        if (!Number.isFinite(v)) { notify('Type a value like 4.7k, 22u or 330.'); i.value = got.parts.find((p) => p.id === i.dataset.part).shown; return; }
        this.renew(item, i, 'preview', { id: item.id, values: { ...item.values, [i.dataset.part]: v } });
      };
    });
    li.querySelector('form').onsubmit = (e) => e.preventDefault();
    this.count();
  }

  async renew(item, from, how, body) {
    from.disabled = true;
    try { this.fill(item, await call(`teach/exam/${how}`, body)); } catch (e) { notify(e.message); from.disabled = false; from.focus?.(); }
  }

  async give(b) {
    b.disabled = true;
    const f = (n) => Number(this.view.querySelector(`[name=${n}]`).value);
    try {
      const made = await call('teach/exam/create', { title: this.view.querySelector('.title').value, attempts: f('attempts'), hints: f('hints'), circuits: this.chosen.map((c) => ({ id: c.id, values: c.values })) });
      await this.done();
      notify(`${made.title} is open. Students see it now, without any expected values.`);
    } catch (e) { notify(e.message); b.disabled = false; }
  }
}

// The instructor's page: all labs, the class in each of them, and the switch between Practice and Exam.

import { ExamBuilder } from './exam.js';
import { call, el, esc, notify } from './net.js';

const when = (t) => new Date(t).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });

export class Teach {
  constructor(view) { this.view = view; }

  async open() {
    this.data = await call('teach');
    this.draw();
    return this.data;
  }

  draw() {
    const { labs } = this.data, open = labs.filter((l) => !l.archived), old = labs.filter((l) => l.archived), exams = open.filter((l) => l.mode === 'exam');
    const people = new Set(labs.flatMap((l) => l.students.map((s) => s.name)));
    this.view.className = 'teach';
    this.view.innerHTML = `<header><div><h1>Your course</h1><p>${open.length} labs, ${open.reduce((a, l) => a + l.circuits.length, 0)} circuits, ${people.size} ${people.size === 1 ? 'student' : 'students'} at work</p></div>
        <button type="button" class="main" data-build>Build an exam</button></header>
      ${exams.length ? '<section><h2>Exam</h2><ul data-list="exam"></ul></section>' : ''}
      <section><h2>Practice</h2><ul data-list="practice"></ul></section>
      ${this.data.single.length ? `<section><h2>Single circuits</h2><ul><li class="wide"><div class="what"><p>${this.data.single.map(esc).join(', ')}</p></div><div class="do"><a class="button" href="/classic/">Open the workshop</a></div></li></ul></section>` : ''}
      ${old.length ? '<section><h2>Closed</h2><ul data-list="old"></ul></section>' : ''}`;
    this.view.querySelector('[data-build]').onclick = (e) => { e.target.disabled = true; new ExamBuilder(this.view, () => this.open()).open().catch((x) => { notify(x.message); this.draw(); }); };
    const put = (name, list) => { const host = this.view.querySelector(`[data-list="${name}"]`); if (host) host.replaceChildren(...list.map((l) => this.row(l))); };
    put('exam', exams); put('practice', open.filter((l) => l.mode !== 'exam')); put('old', old);
  }

  row(l) {
    const exam = l.mode === 'exam', n = l.students.length;
    const state = !l.published && !l.archived ? 'Draft, students can\'t see it yet' : exam ? (l.released ? 'Results are out' : `${l.handed_in} handed in`) : 'Open to students';
    const li = el(`<li data-lab="${l.id}"><div class="what">${l.number ? `<small>${esc(l.number)}</small>` : ''}<h3>${esc(l.title)}</h3><p>${l.circuits.map(esc).join(', ')}</p></div>
      <div class="class"><p><b>${n}</b> ${n === 1 ? 'student' : 'students'}. ${state}.</p>${l.missed ? `<p class="missed">Most missed: ${esc(l.missed.label)}, ${l.missed.wrong} of ${l.missed.of} wrong</p>` : ''}</div>
      <div class="do"></div></li>`);
    const add = (label, run, main) => { const b = el(`<button type="button" ${main ? 'class="main"' : ''}>${label}</button>`); b.onclick = () => run(b); li.querySelector('.do').append(b); };
    if (n) add('See the class', () => this.people(l));
    if (l.archived) return li;
    if (!l.ready || !l.published) { li.querySelector('.do').append(el('<a class="button" href="/classic/">Review and publish</a>')); return li; }
    if (exam) add(l.released ? 'Hide the results' : 'Release the results', (b) => this.change(b, l, l.released ? 'hide' : 'release'), !l.released && l.handed_in > 0);
    if (exam && l.built && !n) add('Delete', (b) => this.change(b, l, 'remove'));
    else if (exam) add('Back to practice', (b) => this.change(b, l, 'practice'));
    else add('Give as exam', () => this.exam(l));
    return li;
  }

  async change(b, l, action, body = {}) {
    b.disabled = true;
    try {
      await call(`teach/${l.id}/${action}`, body);
      await this.open();
      notify({ exam: `${l.title} is now an exam.`, practice: `${l.title} is open for practice.`, release: 'Students can see their results now.', hide: 'Results are hidden again.', remove: `${l.title} is gone.` }[action]);
    } catch (e) { notify(e.message); b.disabled = false; }
  }

  exam(l) {
    const box = el(`<dialog class="ask" aria-label="Give as exam"><h2>Give as exam</h2><p>${esc(l.title)}. Students see no expected values and no simulation. ${l.students.length ? 'The practice version closes, and its record stays with you.' : ''}</p>
      <form><label>Attempts for each reading<input name="max_attempts" type="number" min="1" max="20" value="3" required></label>
      <label>Hints for each question<input name="max_hints" type="number" min="0" max="2" value="1" required></label>
      <div><button type="button" data-no>Cancel</button><button type="submit" class="main">Start the exam</button></div></form></dialog>`);
    document.body.append(box); box.showModal();
    box.addEventListener('close', () => box.remove());
    box.querySelector('[data-no]').onclick = () => box.close();
    box.querySelector('form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const f = e.target;
      await this.change(f.querySelector('.main'), l, 'exam', { max_attempts: Number(f.max_attempts.value), max_hints: Number(f.max_hints.value) });
      box.close();
    });
  }

  people(l) {
    const box = el(`<dialog class="card" aria-label="The class"><article><header><h2>${esc(l.title)}</h2><p>${l.count} readings in ${l.circuits.length} circuits</p></header>
      <table><tr><th>Student</th><th>Measured</th><th>Right</th><th>Hints used</th><th>${l.mode === 'exam' ? 'Handed in' : ''}</th></tr>
      ${l.students.map((s) => `<tr><td>${esc(s.name)}</td><td>${s.done} of ${l.count}</td><td>${s.right}</td><td>${s.hints}</td><td>${s.submitted_at ? when(s.submitted_at) : l.mode === 'exam' ? 'Not yet' : ''}</td></tr>`).join('')}</table>
      <footer><p>${l.missed ? `Most missed: ${esc(l.missed.label)} in “${esc(l.missed.circuit)}”.` : ''}</p><div><button type="button" class="main" data-close>Close</button></div></footer></article></dialog>`);
    document.body.append(box); box.showModal();
    box.addEventListener('close', () => box.remove());
    box.querySelector('[data-close]').onclick = () => box.close();
  }
}

// A guided session: fix a mistake, watch, predict, explain it back, then one question without help.
// The steps are ready at once. If a language model is there, it swaps in questions for this student.

import { call, el, esc, notify } from './net.js';

const NAMES = { mistake: 'Fix', lesson: 'Watch', predict: 'Predict', explain: 'Explain', alone: 'Alone' };
const ORDER = Object.keys(NAMES);
const OWN = ['predict', 'explain', 'alone']; // what a model may replace
const NUMBER = /[-−]?\d+(?:[.,]\d+)?/;

export class Study {
  constructor(view) { this.view = view; this.did = {}; this.steps = {}; }

  get tutor() { return this.view.tutor; }
  get url() { return `tutor/${this.view.key}/study`; }
  get list() { return ORDER.filter((id) => this.steps[id]); }
  live(turn) { return this.turn === turn && this.view.mode === 'study' && this.node.isConnected; }

  tray() {
    this.node = el('<div class="study"><header><ol class="track" aria-label="Steps of this session"></ol><p class="by"></p></header><div class="part"></div></div>');
    this.part = this.node.querySelector('.part');
    return this.node;
  }

  open(hush = false) { return (this.ready = this.begin(hush)); }

  async begin(hush) {
    const turn = (this.turn = {});
    if (!this.plan) {
      this.plan = await call(this.url, {});
      if (this.view.lab.lesson) this.steps.lesson = {};
      this.plan.steps.forEach((s) => { this.steps[s.id] = s; });
      this.token = this.plan.token;
      if (this.view.recall().lesson) this.did.lesson = true;
    }
    if (!this.live(turn)) return;
    this.track();
    const first = this.list.find((id) => !(id in this.did));
    if (!first) { this.finish(true); return; }
    const landing = !this.greeted;
    this.greeted = true;
    if (this.plan.again && landing && this.steps.explain) { // one idea was missing last time
      await this.show(first, { hush: true });
      if (!hush && this.at === first && this.view.mode === 'study') this.tutor.say(this.plan.why, { quiet: true, chips: [{ label: 'Ask me again', run: () => this.show('explain') }, ...(first === 'lesson' ? [{ label: 'Start the lesson', run: () => this.view.play() }] : [])] });
      return;
    }
    this.show(first, { hush, landing });
  }

  track() {
    const host = this.node.querySelector('.track');
    host.replaceChildren(...this.list.map((id) => {
      const state = id in this.did ? (this.did[id] ? 'was good' : 'was') : '', li = el(`<li><button type="button" data-step="${id}" class="${state}" ${id === this.at ? 'aria-current="step"' : ''}>${NAMES[id]}</button></li>`);
      li.firstChild.onclick = () => this.show(id);
      return li;
    }));
    this.node.querySelector('.by').textContent = this.source && OWN.includes(this.at) ? `Questions by ${this.source}, numbers by ngspice` : '';
  }

  clear() { // leave the current step without a trace
    const { view } = this;
    view.stopLesson(); view.oral = null; view.closeSheet();
    view.paper.onPen = null; view.paper.point(null); view.paper.forget();
    if (view.paper.mode !== 'generator') view.paper.setMode('generator');
  }

  async show(id, { hush = false, landing = false } = {}) {
    const turn = (this.turn = {}), before = this.at;
    this.clear(); this.at = id; this.over = false; this.track();
    if (id !== 'lesson') this.tutor.stop();
    if (before === 'predict' || before === 'alone') await this.view.perform([{ reset: true }]);
    if (!this.live(turn)) return;
    if (id === 'lesson') {
      this.part.replaceChildren(this.view.learnTray());
      if (!hush) this.tutor.say(landing ? this.view.lab.question : 'Press play, or go to the next step.', { quiet: true, chips: [{ label: this.view.lessonAt ? 'Continue the lesson' : 'Start the lesson', run: () => this.view.play() }, ...(landing ? this.view.chips().slice(0, 2) : [{ label: 'Skip it', run: () => this.next() }])] });
      return;
    }
    if (OWN.includes(id)) await this.wait(turn);
    if (!this.live(turn)) return;
    this.track();
    await this[id](this.steps[id], { turn, hush, quiet: landing });
  }

  get rest() { // steps still open. A lesson you jumped over stays behind you.
    const now = ORDER.indexOf(this.at), open = this.list.filter((id) => !(id in this.did) && id !== this.at && (id !== 'lesson' || now < 1));
    return [...open.filter((id) => ORDER.indexOf(id) > now), ...open.filter((id) => ORDER.indexOf(id) < now)];
  }

  next() {
    const [to] = this.rest;
    if (this.at === 'lesson') this.did.lesson = true;
    if (to) this.show(to); else this.finish();
  }

  // ---- questions chosen for this student

  prepare() {
    this.deep ||= call(this.url, { deep: true }).then((p) => {
      if (!p.steps?.length || OWN.some((id) => id in this.did)) return;
      p.steps.forEach((s) => { this.steps[s.id] = s; });
      this.token = p.token; this.source = p.source; this.reason = p.why;
    }).catch(() => {}).finally(() => { this.settled = true; });
    return this.deep;
  }

  async wait(turn) { // a few seconds at most, the written questions are always there
    if (OWN.some((id) => id in this.did)) return;
    const plan = this.prepare();
    if (this.settled) return;
    this.part.innerHTML = '<p class="wait">Choosing questions that fit your record</p>';
    await Promise.race([plan, new Promise((r) => { setTimeout(r, 9000); })]);
    if (!this.settled && this.live(turn)) this.settled = true; // too slow: stay with what we have
  }

  intro() { // why these questions, said once
    const say = this.reason;
    this.reason = '';
    return say ? `${say} ` : '';
  }

  // ---- fix

  async mistake(s, { hush, quiet }) {
    this.prepare();
    this.part.innerHTML = '';
    const box = el(`<form class="fix"><label for="fixed">${esc(s.label)}</label><span class="field"><input id="fixed" inputmode="decimal" autocomplete="off" required></span><button type="submit" class="main">Check it</button><p>You typed <b>${esc(s.typed)}</b> before.</p></form>`);
    this.part.append(box);
    box.onsubmit = async (e) => {
      e.preventDefault();
      const { record } = this.view, b = box.querySelector('button'), typed = box.querySelector('input').value.trim();
      b.disabled = true;
      try {
        const d = await record.load(), r = await record.act('measure', { idx: s.row, value: typed });
        d.values[s.row] = r; record.count();
        if (r.status === 'inside') {
          this.did.mistake = true; this.over = true; this.track();
          box.querySelector('p').innerHTML = `From <b>${esc(s.typed)}</b> to <b>${esc(typed)}</b>. It is saved in your report.`;
          this.tutor.say('Right. That one is fixed, and saved in your report.', { chips: [this.go()] });
        } else {
          const m = await call(`tutor/${this.view.key}/meaning`, { idx: s.row, value: typed }).catch(() => null);
          this.tutor.say(m?.say || 'Not yet. Measure once more.', { clip: m?.clips?.say, chips: [{ label: 'Measure it on the scope', run: () => this.view.go('scope') }, { label: 'Come back to it later', run: () => { this.did.mistake = false; this.next(); } }] });
        }
      } catch (x) { notify(x.message); }
      b.disabled = false;
    };
    if (!hush) this.tutor.say(s.ask, { quiet: quiet && !navigator.userActivation?.hasBeenActive, chips: [{ label: 'Measure it on the scope', run: () => this.view.go('scope') }, { label: 'Why is that wrong?', ask: `Why is ${s.typed} wrong for ${s.label}?` }] });
    box.querySelector('input').focus({ preventScroll: true });
  }

  // ---- predict

  async predict(s, { turn, hush, quiet }) {
    const { view } = this;
    if (s.choices) { this.choose(s, { turn, hush, quiet }); return; }
    await view.set(s.settings);
    if (!this.live(turn)) return;
    view.paper.startGuess(s.in, s.before);
    let points = null;
    const box = el(`<div class="round"><p>Dashed is the output before the change. Draw the new one on the paper.</p>
      <button type="button" data-clear>Start over</button><button type="button" class="main" data-show disabled>Show the real one</button></div>`);
    const show = box.querySelector('[data-show]');
    view.paper.onPen = (p) => { points = p; show.disabled = !p; if (!p) this.tutor.say('Keep going. Draw at least one full cycle.', { quiet: true }); };
    box.querySelector('[data-clear]').onclick = () => { view.paper.startGuess(s.in, s.before); points = null; show.disabled = true; };
    show.onclick = async () => {
      show.disabled = true;
      try {
        const a = await call(this.url, { token: this.token, points: points.map((v) => +v.toPrecision(5)) });
        if (!this.live(turn)) return;
        view.paper.reveal(a.out);
        view.paper.onPen = null;
        this.did.predict = a.good; this.over = true; this.track();
        view.log.push({ kind: 'guess', good: +a.good, of: 1 });
        box.dataset.verdict = a.verdict;
        box.querySelector('p').textContent = 'Dotted: your guess. Color: ngspice.';
        box.querySelector('[data-clear]').hidden = true;
        show.replaceWith(this.button());
        this.tutor.say(`${a.title} ${a.say}`, { chips: [{ label: 'Tell me more', ask: 'Why does the output change like that?' }, { label: 'Draw it again', run: () => this.show('predict') }] });
      } catch (e) { notify(e.message); show.disabled = false; }
    };
    this.part.replaceChildren(box);
    if (!hush) this.tutor.say(this.intro() + s.ask, { clip: s.clips?.ask, quiet, chips: [] });
  }

  choose(s, { turn, hush, quiet }) {
    const { view } = this;
    const box = el(`<div class="round choose"><p>Decide first. Then the circuit answers.</p>${s.choices.map((c, k) => `<button type="button" data-k="${k}">${esc(c)}</button>`).join('')}</div>`);
    const pick = async (k) => {
      if (this.over) return;
      this.over = true; view.answerBy = null;
      try {
        const a = await call(this.url, { token: this.token, pick: k });
        if (!this.live(turn)) return;
        box.querySelectorAll('button').forEach((b, q) => { b.disabled = true; b.classList.toggle('right', q === a.right); b.classList.toggle('wrong', q === k && !a.good); });
        box.querySelector('p').textContent = 'Dotted: before the change.';
        this.did.predict = a.good; this.track();
        view.log.push({ kind: 'guess', good: +a.good, of: 1 });
        await view.perform([{ ghost: true }, { set: s.settings }], { lesson: true });
        box.append(this.button());
        this.tutor.say(`${a.title} ${a.say}`, { chips: [{ label: 'Tell me more', ask: 'Why does the output change like that?' }] });
      } catch (e) { notify(e.message); this.over = false; }
    };
    box.querySelectorAll('[data-k]').forEach((b) => { b.onclick = () => pick(+b.dataset.k); });
    view.answerBy = (text) => { const k = view.closest(text, s.choices); if (k >= 0) pick(k); return k >= 0; };
    this.part.replaceChildren(box);
    if (!hush) this.tutor.say(this.intro() + s.ask, { clip: s.clips?.ask, quiet, chips: [] });
  }

  // ---- explain

  async explain(s, { hush, quiet }) {
    const box = el(`<div class="oral"><form><textarea rows="2" maxlength="1200" aria-label="Your answer" placeholder="Press the yellow button and talk, or type here"></textarea>
      <button class="main" type="submit">That's my answer</button></form><ul class="ideas">${'<li></li>'.repeat(s.ideas)}</ul></div>`);
    const text = box.querySelector('textarea'), b = box.querySelector('button'), list = box.querySelector('.ideas');
    list.querySelectorAll('li').forEach((li, k) => { li.textContent = k ? 'and a second idea' : 'I listen for one idea'; });
    this.answer = async (words) => {
      if (words) text.value = words;
      b.disabled = true;
      this.tutor.think('Listening for the ideas');
      try {
        const r = await call(this.url, { token: this.token, text: text.value });
        const paint = (all) => { list.innerHTML = r.ideas.map((i) => `<li class="${i.heard ? 'yes' : ''}">${i.heard || all ? esc(i.label) : 'One idea still missing'}</li>`).join(''); };
        paint(false);
        const heard = r.ideas.filter((i) => i.heard).length, lost = r.ideas.filter((i) => !i.heard).map((i) => i.label);
        this.did.explain = r.done; this.missing = lost[0] || ''; this.over = r.done; this.track();
        this.view.log.push({ kind: 'oral', heard, of: r.ideas.length, missing: lost });
        this.tutor.say(r.reply, { source: r.source, clip: r.clips?.reply, chips: [this.go(), ...(r.done ? [] : [{ label: 'Show a good answer', run: () => { paint(true); this.tutor.say(r.model, { clip: r.clips?.model, chips: [this.go()] }); } }])] });
        b.textContent = 'Answer again';
      } catch (e) { this.tutor.say(e.message, { quiet: true }); }
      b.disabled = false;
    };
    box.querySelector('form').onsubmit = (e) => { e.preventDefault(); this.answer(); };
    this.view.oral = { spoken: (t) => { // you can fix what the microphone misheard before it counts
      text.value = `${text.value} ${t}`.trim();
      this.tutor.say('Here is what I heard. Fix it if I got a word wrong.', { quiet: true });
      text.focus();
      return true;
    } };
    this.part.replaceChildren(box);
    if (!hush) this.tutor.say(this.intro() + s.ask, { clip: s.clips?.ask, quiet, chips: [] });
  }

  // ---- alone

  async alone(s, { turn, hush, quiet }) {
    const { view } = this;
    this.tries = 0;
    view.paper.setMode('desk'); // no waves here, they would give the answer away
    view.head();
    await view.set(s.settings);
    if (!this.live(turn)) return;
    const sheet = (view.sheet = el(`<article class="desk alone"><header><h2>On your own</h2></header><p class="task">${esc(s.ask)}</p>
      <form><span class="field"><input inputmode="decimal" autocomplete="off" aria-label="Your answer in ${esc(s.unit)}" required><b>${esc(s.unit)}</b></span><button type="submit" class="main">That's it</button></form><p class="result" role="status"></p></article>`));
    view.stage.append(sheet);
    const input = sheet.querySelector('input'), b = sheet.querySelector('button'), out = sheet.querySelector('.result');
    this.check = async (typed) => {
      if (typed !== undefined) input.value = typed;
      b.disabled = true;
      try {
        const a = await call(this.url, { token: this.token, value: input.value, tries: this.tries++ });
        if (!this.live(turn)) return;
        sheet.dataset.state = a.good ? 'right' : 'wrong';
        out.textContent = a.done ? a.say : '';
        if (a.done) {
          this.did.alone = a.good; this.over = true; this.track();
          input.disabled = true;
          this.part.replaceChildren(el('<div class="round"><p>Now the circuit can show it.</p></div>'));
          this.part.firstChild.append(this.button());
        } else { b.disabled = false; input.select(); }
        this.tutor.say(`${a.title} ${a.say}`, { chips: a.done ? [this.go(), { label: 'Tell me more', ask: 'Can you explain that calculation?' }] : [] });
      } catch (e) { notify(e.message); b.disabled = false; }
    };
    sheet.querySelector('form').onsubmit = (e) => { e.preventDefault(); this.check(); };
    this.part.replaceChildren(el('<div class="round"><p>No hints on this one. I explain it right after your answer.</p></div>'));
    const skip = el('<button type="button">Show me how</button>');
    skip.onclick = async () => { this.tries = 1; await this.check('0'); };
    this.part.firstChild.append(skip);
    if (!hush) this.tutor.say(this.intro() + s.ask, { clip: s.clips?.ask, quiet, chips: [] });
    input.focus({ preventScroll: true });
  }

  // ---- the end

  go() { return { label: this.rest.length ? 'Next step' : 'Finish', run: () => this.next() }; }

  button() { const g = this.go(), b = el(`<button type="button" class="main">${g.label}</button>`); b.onclick = g.run; return b; }

  async finish(again = false) {
    const turn = (this.turn = {}), { view, did } = this;
    this.clear(); this.at = 'end'; this.track();
    if (view.lab.params.some((p) => view.values[p.id] !== p.nominal)) await view.perform([{ reset: true }]);
    if (!again) {
      const open = Object.fromEntries(Object.entries(did).filter(([id]) => id !== 'lesson'));
      this.last = await call(this.url, { done: { ...open, missing: this.missing || '' } }).catch(() => ({ say: 'That was the whole session.', next: null }));
      view.log.push({ kind: 'study', ...did });
      view.remember({ missing: null });
    }
    if (!this.live(turn)) return;
    const words = { mistake: ['You fixed your reading', 'The reading is still open'], predict: ['You predicted the output', 'The prediction was off'], explain: ['You explained every idea', `Still open: ${this.missing || 'one idea'}`], alone: ['You solved it alone', 'You needed the solution'] };
    const box = el(`<div class="recap"><ul class="ideas">${this.list.filter((id) => words[id] && id in did).map((id) => `<li class="${did[id] ? 'yes' : ''}">${esc(words[id][did[id] ? 0 : 1])}</li>`).join('')}</ul><button type="button" data-again>Do it again</button></div>`);
    box.querySelector('[data-again]').onclick = () => { this.did = { lesson: true }; this.deep = null; this.settled = false; this.source = ''; this.missing = ''; delete this.steps.mistake; this.show(this.list.find((id) => id !== 'lesson') || 'lesson'); };
    const { next } = this.last || {};
    if (next) { const b = el(`<button type="button" class="main">Next: ${esc(next.title)}</button>`); b.onclick = () => { location.hash = `#/${next.key}/study`; }; box.append(b); }
    this.part.replaceChildren(box);
    this.tutor.say(this.last?.say || 'You finished this one.', { quiet: again, chips: [{ label: 'Type my readings', run: () => view.go('measure') }, ...view.chips().slice(0, 1)] });
  }

  // ---- words typed or spoken to the tutor while a question is open

  heard(text) {
    if (this.view.mode !== 'study' || this.over || /^(go|open|back|home|leave|stop|skip|next|quit)\b/i.test(text)) return false;
    const words = text.trim().split(/\s+/).length;
    if (this.at === 'explain' && words >= 5 && !/\?\s*$/.test(text) && !/^(why|what|how|can|could|show|tell|set|make|explain|i don'?t)\b/i.test(text)) { this.answer(text); return true; }
    if (this.at !== 'alone') return false;
    const n = text.match(NUMBER);
    if (n && words <= 7 && !/\?\s*$/.test(text)) this.check(n[0]);
    else this.tutor.say('This one is yours. Give me a number first, then I explain everything.', { quiet: true, chips: [] });
    return true;
  }

  leave() { this.turn = {}; this.over = true; }
}

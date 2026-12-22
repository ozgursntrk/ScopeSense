// The lab viva: a spoken exam for two. One answers, the other adds what is missing.
// The questions come from the numbers that these two measured.

import { call, el, esc, nice, notify, wait } from './net.js';

const SAVED = 'bench:viva';

export class Viva {
  constructor(lab, host, done) {
    this.lab = lab; this.host = host; this.done = done; this.at = 0; this.seat = 0; this.left = []; this.notes = [[], []];
    this.handsFree = false; this.wantsVoice = false;
  }

  get tutor() { return this.lab.tutor; }

  evidence() {
    const { lab } = this;
    const reads = lab.log.filter((l) => (l.kind === 'reading' && l.main !== false) || (l.kind === 'scope' && ['output', 'output swing', 'ripple', 'collector voltage'].includes(l.name)))
      .map((l) => ({ value: l.reading ?? l.value, settings: l.settings }));
    return { readings: reads.slice(-12), settings: lab.settings() };
  }

  // ---- who is here

  open() {
    let known = [];
    try { known = JSON.parse(localStorage.getItem(SAVED)) || []; } catch { /* private window */ }
    this.host.innerHTML = '';
    const f = el(`<form class="names"><label>You<input name="a" maxlength="20" autocomplete="off" required value="${esc(known[0] || '')}"></label>
      <label>Your partner<input name="b" maxlength="20" autocomplete="off" value="${esc(known[1] || '')}"></label>
      <button class="main" type="submit">Start the viva</button><button type="button" data-leave>Not now</button></form>`);
    f.addEventListener('submit', (e) => {
      e.preventDefault();
      const a = f.a.value.trim(), b = f.b.value.trim();
      this.names = b ? [a, b] : [a, a]; this.alone = !b;
      try { localStorage.setItem(SAVED, JSON.stringify([a, b])); } catch { /* private window */ }
      this.start().catch((x) => { notify(x.message); this.leave(); });
    });
    f.querySelector('[data-leave]').onclick = () => this.leave();
    this.host.append(f);
    const { readings } = this.evidence();
    this.tutor.say(readings.length ? 'I read your numbers. One of you answers, the other one listens, and adds what is missing.' : "You haven't measured anything yet. I'll ask about the circuit on the screen.", { clip: readings.length ? 'viva-open' : 'viva-empty', chips: readings.length ? [] : [{ label: 'Measure first', run: () => { this.leave(); this.lab.go('scope'); } }] });
    f[known[0] ? 'b' : 'a'].focus();
  }

  async start() {
    this.ev = this.evidence();
    this.questions = (await call(`tutor/${this.lab.key}/viva`, this.ev)).questions;
    this.host.innerHTML = '';
    const seat = (k) => `<section class="seat" data-seat="${k}" aria-label="${esc(this.names[k])}"><h3>${esc(this.names[k])}</h3><ul></ul></section>`;
    this.panel = el(`<div class="viva ${this.alone ? 'alone' : ''}">${seat(0)}
      <div class="floor"><p class="count">${this.questions.map(() => '<i></i>').join('')}</p>
        <form><textarea rows="2" maxlength="1200" aria-label="The answer" placeholder="Press the yellow button and talk, or type here"></textarea><button class="main" type="submit"><span>That's my answer</span></button></form>
        <div class="after" hidden></div></div>
      ${this.alone ? '' : seat(1)}</div>`);
    this.host.append(this.panel);
    this.text = this.panel.querySelector('textarea');
    this.form = this.panel.querySelector('form');
    this.form.addEventListener('submit', (e) => { e.preventDefault(); this.answer(); });
    this.text.addEventListener('input', () => this.keep());
    this.text.addEventListener('pointerdown', () => this.keep());
    this.text.addEventListener('focus', () => { if (this.tutor.recorder) this.tutor.deaf(); });
    this.ask();
  }

  // ---- one question

  async ask() {
    const q = (this.q = this.questions[this.at]), { lab } = this;
    this.have = []; this.tries = 0; this.turnOf(this.alone ? 0 : this.at % 2);
    [...this.panel.querySelectorAll('.count i')].forEach((i, k) => { i.className = k < this.at ? 'was' : k === this.at ? 'is' : ''; });
    if (Object.entries(q.values).some(([k, v]) => lab.settings()[k] !== v)) await lab.set(q.values).catch(() => {});
    lab.paper.forget(); lab.paper.point(q.part);
    this.floor(true);
    await this.speak(q.q, q.clips?.q);
    this.mic();
  }

  turnOf(k) {
    this.seat = k;
    this.panel.querySelectorAll('.seat').forEach((s) => s.classList.toggle('on', Number(s.dataset.seat) === k));
  }

  speak(text, clip) { return this.tutor.say(text, { clip, who: this.alone ? '' : this.names[this.seat], chips: [{ label: 'Skip this one', run: () => this.skip() }, { label: 'Finish here', run: () => this.finish() }] }); }

  floor(open) { // the answer box, or what comes after it
    this.form.hidden = !open;
    const after = this.panel.querySelector('.after');
    after.hidden = open; after.innerHTML = '';
    this.text.value = ''; this.text.placeholder = 'Press the yellow button and talk, or type here'; this.keep();
    this.wantsVoice = open;
  }

  mic() { if (this.handsFree && this.wantsVoice && !this.stopped && !this.tutor.recorder) this.tutor.listen(); }

  writing() { this.text.placeholder = 'Writing down what you said…'; }

  spoken(text) { // what the microphone heard, sent in a moment unless you want to fix a word
    if (!this.wantsVoice) return true;
    this.text.value = `${this.text.value} ${text}`.trim();
    const b = this.form.querySelector('button');
    b.classList.add('soon');
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.answer(), 3200);
    return true;
  }

  keep() { clearTimeout(this.timer); this.form?.querySelector('button').classList.remove('soon'); }

  async answer() {
    this.keep();
    const text = this.text.value.trim(), { q } = this, b = this.form.querySelector('button');
    if (b.disabled) return;
    if (text.split(/\s+/).length < 2) { notify('Say a little more. One full sentence is enough.'); return; }
    b.disabled = true;
    let r;
    try { r = await call(`tutor/${this.lab.key}/viva`, { ...this.ev, question: q.id, text, have: this.have, names: this.alone ? [this.names[0], this.names[0]] : [this.names[this.seat], this.names[1 - this.seat]] }); } catch (e) { notify(e.message); b.disabled = false; return; }
    b.disabled = false;
    if (this.stopped || q !== this.q) return;
    r.heard.forEach((h) => { this.note(this.seat, h); this.have.push(h.id); });
    this.tries++;
    const said = [r.wrong, r.reply].filter(Boolean).join(' '), clip = r.wrong ? undefined : r.clips?.reply;
    if (r.missing.length && this.tries < 2) {
      if (!this.alone) this.turnOf(1 - this.seat);
      this.floor(true);
      await this.speak(said, clip);
      this.mic();
      return;
    }
    this.floor(false);
    if (r.missing.length) { this.left.push(...r.missing.map((m) => m.label)); await this.tutor.say(r.model, { clip: r.clips?.model, chips: [] }); } else await this.tutor.say(said, { clip, chips: [] });
    if (this.stopped || q !== this.q) return;
    if (r.reveal) {
      await wait(200);
      this.lab.paper.point(null);
      await this.lab.set(r.reveal.set, { keepOld: true }).catch(() => {});
      if (this.stopped || q !== this.q) return;
      this.tutor.say(r.reveal.say, { clip: r.reveal.clips?.say, chips: [] });
    }
    this.next();
  }

  note(k, h) { // under your name, in your own words
    const n = el(`<li><b>${esc(h.label)}</b><q>${esc(h.quote)}</q></li>`);
    this.notes[k].push(h);
    this.panel.querySelector(`[data-seat="${k}"] ul`).prepend(n);
  }

  next() {
    const last = this.at === this.questions.length - 1, host = this.panel.querySelector('.after');
    host.innerHTML = '';
    const b = el(`<button type="button" class="main">${last ? 'See the card' : `Next question${this.alone ? '' : `, ${esc(this.names[(this.at + 1) % 2])}`}`}</button>`);
    b.onclick = () => { if (last) this.finish(); else { this.at++; this.ask(); } };
    host.append(b);
    b.focus();
  }

  skip() {
    this.tutor.stop(); this.tutor.deaf();
    this.left.push(`Skipped: ${this.q.q}`);
    if (this.at === this.questions.length - 1) this.finish(); else { this.at++; this.ask(); }
  }

  // ---- the end

  finish() {
    const { lab, names, notes, left } = this, asked = this.at + (this.form.hidden ? 1 : 0);
    this.stop();
    if (!notes[0].length && !notes[1].length) { this.leave(); return; }
    lab.log.push({ kind: 'viva', names: this.alone ? [names[0]] : names, heard: notes.map((n) => n.length), left });
    const col = (k) => `<section><h3>${esc(names[k])}</h3>${notes[k].length ? `<ul>${notes[k].map((h) => `<li><b>${esc(h.label)}</b><q>${esc(h.quote)}</q></li>`).join('')}</ul>` : '<p>Did not get to an idea yet.</p>'}</section>`;
    const read = this.ev.readings.at(-1);
    const box = el(`<dialog class="card vivacard" aria-label="Viva card"><article><header><h2>Who explained what</h2><p>${esc(lab.lab.title)}, ${new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })}. ${asked} ${asked === 1 ? 'question' : 'questions'}${read ? ` about your ${nice(read.value)} ${lab.lab.unit}` : ''}.</p></header>
      <div class="both ${this.alone ? 'alone' : ''}">${col(0)}${this.alone ? '' : col(1)}</div>
      ${left.length ? `<section><h3>Nobody said this yet</h3><ul class="open">${left.map((q) => `<li>${esc(q)}</li>`).join('')}</ul></section>` : ''}
      <footer><p>The words in quotes are yours. This is practice, not a grade.</p><div><button type="button" data-close>Close</button><button type="button" class="main" data-print>Print or save as PDF</button></div></footer></article></dialog>`);
    document.body.append(box);
    box.showModal();
    box.querySelector('[data-close]').onclick = () => box.close();
    box.querySelector('[data-print]').onclick = () => print();
    box.addEventListener('close', () => box.remove());
    this.done();
    lab.paper.point(null); lab.paper.forget();
    this.tutor.say("That's the viva. Here is who explained what.", { clip: 'viva-close', chips: lab.chips() });
  }

  stop() { this.stopped = true; this.wantsVoice = false; clearTimeout(this.timer); this.tutor.deaf(); }

  leave() { this.stop(); this.tutor.stop(); this.lab.paper.point(null); this.done(); this.tutor.say('What next?', { quiet: true, chips: this.lab.chips() }); }
}

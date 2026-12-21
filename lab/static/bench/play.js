// Two games on the real paper: draw the output before you see it, and find the broken part.

import { call, el, esc, notify } from './net.js';

export class Guess {
  constructor(lab, host, done) { this.lab = lab; this.host = host; this.done = done; this.good = 0; this.tried = 0; }

  async start(number = 0) {
    const { lab } = this;
    this.r = await call(`tutor/${lab.key}/guess`, { number });
    await lab.set(this.r.settings);
    if (this.over) return;
    lab.paper.startGuess(this.r.in);
    lab.paper.onPen = (points) => {
      this.points = points;
      this.show.disabled = !points;
      if (!points) lab.tutor.say('Keep going. Draw at least one full cycle.', { quiet: true });
    };
    this.host.innerHTML = '';
    this.host.append(el(`<div class="round"><div class="count">${Array.from({ length: this.r.rounds }, (_, k) => `<i class="${k < this.r.number ? 'was' : k === this.r.number ? 'is' : ''}"></i>`).join('')}</div>
      <p>The gray line is the input. Draw the output on the paper.</p>
      <button type="button" data-clear>Start over</button><button type="button" class="main" data-show disabled>Show the real one</button></div>`));
    this.show = this.host.querySelector('[data-show]');
    this.show.onclick = () => this.compare();
    this.host.querySelector('[data-clear]').onclick = () => { lab.paper.startGuess(this.r.in); lab.paper.guess.truth = null; this.show.disabled = true; };
    lab.tutor.say(this.r.ask, { clip: this.r.voice, chips: [{ label: 'Leave', run: () => this.leave() }] });
  }

  async compare() {
    const { lab, r } = this;
    this.show.disabled = true;
    try {
      const a = await call(`tutor/${lab.key}/guess`, { number: r.number, points: this.points.map((v) => +v.toFixed(3)) });
      if (this.over) return;
      this.host.querySelector('[data-clear]').hidden = true;
      this.host.querySelector('p').textContent = 'Dotted: your guess. Color: ngspice.';
      lab.paper.reveal(a.out);
      this.tried++; this.good += a.good;
      const last = r.number === r.rounds - 1;
      const next = last ? { label: 'Done', run: () => this.leave() } : { label: 'Next one', run: () => this.start(r.number + 1).catch((e) => notify(e.message)) };
      this.show.replaceWith(Object.assign(el(`<button type="button" class="main">${next.label}</button>`), { onclick: next.run }));
      this.host.querySelector('.round').dataset.verdict = a.verdict;
      lab.tutor.say(`${a.title} ${a.say}`, { chips: [{ label: 'Why?', ask: 'Why does the output look like that?' }, { label: 'Try this one again', run: () => this.start(r.number).catch((e) => notify(e.message)) }] });
    } catch (e) { notify(e.message); this.show.disabled = false; }
  }

  leave() {
    this.stop();
    this.done();
  }

  stop() {
    this.over = true;
    if (this.tried) this.lab.log.push({ kind: 'guess', good: this.good, of: this.tried });
    this.tried = 0;
  }
}

export class Fault {
  constructor(lab, host, done) { this.lab = lab; this.host = host; this.done = done; this.seen = []; }

  async start() {
    const { lab } = this;
    this.r = await call(`tutor/${lab.key}/fault`, {});
    if (this.over) return;
    lab.paper.startMystery();
    this.host.innerHTML = '';
    this.host.append(el(`<div class="hunt">
      <div class="measure"><p><b>Measure</b> <span class="count">${'<i class="is"></i>'.repeat(this.r.limit)}</span></p><div>${this.r.probes.map((p) => `<button type="button" data-at="${p.id}">${esc(p.name)}</button>`).join('')}</div></div>
      <div class="suspects"><p><b>Accuse</b></p><div>${this.r.suspects.map((s) => `<button type="button" data-suspect="${s.id}">${esc(s.label)}</button>`).join('')}</div></div></div>`));
    this.host.querySelectorAll('[data-at]').forEach((b) => { b.onclick = () => this.measure(b.dataset.at); });
    this.host.querySelectorAll('[data-suspect]').forEach((b) => { b.onclick = () => this.accuse(b); });
    const { paper } = lab;
    this.pins = this.r.probes.map((p) => {
      const [x, y] = paper.draw.probes[p.id], pin = el(`<button type="button" class="pin" data-pin="${p.id}" aria-label="Measure here: ${esc(p.name)}"></button>`);
      pin.place = () => { pin.style.left = `${paper.ox + x * paper.s}px`; pin.style.top = `${paper.oy + y * paper.s}px`; };
      pin.onclick = () => this.measure(p.id);
      lab.stage.append(pin);
      return pin;
    });
    this.place = () => this.pins.forEach((p) => p.place());
    this.place();
    this.watch = new ResizeObserver(this.place);
    this.watch.observe(lab.stage);
    lab.tutor.say('One part of this circuit may be lying. You get two measurements. Choose well.', { clip: 'fault', chips: [{ label: 'Leave', run: () => this.leave() }] });
  }

  async measure(at) {
    const { lab, r } = this, again = this.seen.find((s) => s.probe === at);
    if (this.over || this.busy) return;
    if (!again && (this.closed || this.seen.length >= r.limit)) { lab.tutor.say('No measurements left. Who did it?', { quiet: true }); return; }
    this.busy = true;
    let m = again;
    try { m ||= await call(`tutor/${lab.key}/fault`, { token: r.token, probe: at }); } catch (e) { notify(e.message); return; } finally { this.busy = false; }
    if (this.over) return;
    if (!again) this.seen.push(m);
    lab.paper.probe(m);
    this.host.querySelectorAll('.measure .count i').forEach((i, k) => { i.className = k < this.seen.length ? 'was' : 'is'; });
    this.host.querySelectorAll('[data-at]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.at === at));
    this.pins.forEach((p) => { p.classList.toggle('on', p.dataset.pin === at); });
    const spent = this.seen.length >= r.limit;
    this.host.querySelectorAll('[data-at]').forEach((b) => { b.disabled = spent && !this.seen.some((s) => s.probe === b.dataset.at); });
    this.pins.forEach((p) => { p.hidden = spent && !this.seen.some((s) => s.probe === p.dataset.pin); });
    if (!this.closed) lab.tutor.say(m.shows === m.should ? `${m.name}: ${m.shows}. That is what a healthy circuit shows.` : `${m.name}: ${m.shows}. A healthy circuit shows ${m.should}.`, { chips: [{ label: 'Leave', run: () => this.leave() }] });
  }

  async accuse(b) {
    const { lab, r } = this;
    if (!this.seen.length) { lab.tutor.say('Measure first. A guess without evidence is not engineering.', { quiet: true }); return; }
    const all = [...this.host.querySelectorAll('[data-suspect]')];
    all.forEach((q) => { q.disabled = true; });
    try {
      const a = await call(`tutor/${lab.key}/fault`, { token: r.token, suspect: b.dataset.suspect, done: this.seen.map((s) => s.probe) });
      if (this.over) return;
      this.closed = true;
      b.classList.add(a.right ? 'right' : 'wrong');
      all.find((q) => q.dataset.suspect === a.truth).classList.add('right');
      lab.log.push({ kind: 'fault', right: a.right, proved: a.proved, label: a.label });
      if (a.part) lab.paper.point(a.part, 'here');
      lab.tutor.say(`${a.title} ${a.say}`, { chips: [{ label: 'Another case', run: () => { this.stop(); lab.startFault(); } }, { label: 'Done', run: () => this.leave() }] });
    } catch (e) { notify(e.message); all.forEach((q) => { q.disabled = false; }); }
  }

  leave() { this.stop(); this.done(); }

  stop() { this.over = true; this.watch?.disconnect(); this.pins?.forEach((p) => p.remove()); this.pins = []; }
}

// Three ways to find out if you understood: a reading, a spoken answer, and a game.

import { call, el, esc, nice, notify, wait } from './net.js';

export function readingPanel(lab) {
  const { unit, ask } = lab.lab, takesPhotos = ['rc-lowpass', 'diode-halfwave'].includes(lab.key);
  const box = el(`<div class="reading">
    <form><label for="reading">${esc(ask)}</label>
      <span class="field"><input id="reading" inputmode="decimal" autocomplete="off" required><b>${unit}</b></span>
      <button class="main" type="submit">Check it</button>${takesPhotos ? '<button type="button" data-photo>Use a photo</button>' : ''}</form>
    <div class="scale" aria-hidden="true"></div>
  </div>`);
  const form = box.querySelector('form'), input = box.querySelector('input');
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const v = Number(input.value.replace(',', '.').trim());
    if (!input.value.trim() || !Number.isFinite(v)) { notify('Type a number, like 1.69.'); input.focus(); return; }
    try {
      const r = await call(`tutor/${lab.key}/check`, { reading: v, settings: lab.settings() });
      lab.log.push({ kind: 'reading', ...r });
      scale(box.querySelector('.scale'), r);
      box.dataset.verdict = r.verdict;
      const chips = [];
      if (r.next) {
        chips.push({ label: r.next.label, run: async () => {
          await lab.set({ [r.next.param]: r.next.value }, { keepOld: true });
          input.value = ''; input.focus();
          box.querySelector('.scale').innerHTML = '';
          lab.tutor.say('Now measure again. What does it show this time?', { chips: [] });
        } });
      }
      if (r.saveable) {
        chips.push({ label: 'Save to my lab record', run: async () => {
          await call(`labs/${lab.lab.id}/measure`, { idx: lab.lab.reading, value: String(v) });
          lab.saved = v;
          lab.tutor.say(`Saved. ${v} ${unit} is in your lab record.`, { chips: lab.chips() });
        } });
      }
      lab.paper.point(r.part);
      lab.tutor.say(`${r.title} ${r.say}`, { chips: chips.length ? chips : lab.chips() });
    } catch (x) { notify(x.message); }
  });
  box.querySelector('[data-photo]')?.addEventListener('click', () => photo(lab, (v) => { input.value = v; form.requestSubmit(); }));
  return box;
}

// ---- a photo of a real scope

const STEPS = [1, 2, 5];
const volts = [-2, -1, 0, 1].flatMap((e) => STEPS.map((s) => s * 10 ** e)).filter((v) => v >= 0.05 && v <= 10);
const times = [-6, -5, -4, -3, -2].flatMap((e) => [1, 2, 2.5, 5].map((s) => +(s * 10 ** e).toPrecision(2))).filter((v) => v <= 0.02);
const unitV = (v) => (v < 1 ? `${+(v * 1000).toPrecision(3)} mV` : `${v} V`);
const unitS = (s) => (s < 1e-3 ? `${+(s * 1e6).toPrecision(3)} µs` : `${+(s * 1e3).toPrecision(3)} ms`);

export function photo(lab, use) {
  const pick = el('<input type="file" accept="image/*" capture="environment" hidden>');
  document.body.append(pick);
  pick.addEventListener('cancel', () => pick.remove());
  pick.onchange = async () => {
    const file = pick.files[0];
    pick.remove();
    if (!file) return;
    const send = (extra = {}) => { const f = new FormData(); f.append('file', file); Object.entries(extra).forEach(([k, v]) => f.append(k, v)); return call(`tutor/${lab.key}/photo`, f); };
    lab.tutor.think('Finding the screen in your photo');
    let seen;
    try { seen = await send(); } catch (e) { lab.tutor.say(e.message, { quiet: true }); return; }
    lab.tutor.say(seen.vdiv && seen.sdiv ? 'I read the scales off the screen. Check them before you go on.' : 'I found the screen. Now copy the two scales from it.', { chips: [] });
    const near = (list, v) => list.reduce((a, b) => (Math.abs(Math.log(b / v)) < Math.abs(Math.log(a / v)) ? b : a));
    const options = (list, name, v) => `<option value="">Choose</option>${list.map((q) => `<option value="${q}" ${v && near(list, v) === q ? 'selected' : ''}>${name(q)}</option>`).join('')}`;
    const box = el(`<dialog class="photo" aria-label="Photo of your scope"><header><h2>Your scope</h2><button type="button" class="icon" aria-label="Close"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></header>
      <div class="pic"><img alt="The screen found in your photo"><canvas hidden></canvas></div>
      <form><label>Volts per square<select name="volts" required>${options(volts, unitV, seen.vdiv)}</select></label>
      <label>Time per square<select name="seconds" required>${options(times, unitS, seen.sdiv)}</select></label>
      <label>Trace<select name="channel"><option value="yellow">Yellow</option><option value="cyan">Cyan</option></select></label>
      <button class="main" type="submit">Read the trace</button></form><div class="found" aria-live="polite"></div></dialog>`);
    box.querySelector('img').src = seen.picture;
    document.body.append(box);
    box.showModal();
    box.querySelector('.icon').onclick = () => box.close();
    box.addEventListener('close', () => box.remove());
    box.querySelector('form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const f = e.target, out = box.querySelector('.found');
      out.textContent = 'Following the trace…';
      try {
        const r = await send({ volts: f.volts.value, seconds: f.seconds.value, channel: f.channel.value, settings: JSON.stringify(lab.settings()) });
        const c = box.querySelector('canvas');
        c.hidden = false; box.querySelector('img').hidden = true;
        overlay(c, r);
        out.innerHTML = `<p><b>${nice(r.vpp)} Vpp</b> at <b>${nice(r.frequency, 'Hz')}</b></p>${r.notes.map((q) => `<p>${esc(q)}</p>`).join('')}<div><button type="button" data-again>Look at the photo</button><button type="button" class="main" data-use>Use this reading</button></div>`;
        out.querySelector('[data-again]').onclick = () => { c.hidden = true; box.querySelector('img').hidden = false; };
        out.querySelector('[data-use]').onclick = () => { box.close(); use(r.vpp, r); };
      } catch (x) { out.textContent = x.message; }
    });
  };
  pick.click();
}

function overlay(c, r) {
  const w = c.clientWidth, h = c.clientHeight, d = Math.min(2, devicePixelRatio), x = c.getContext('2d');
  c.width = w * d; c.height = h * d; x.scale(d, d);
  const top = Math.max(...r.wave.map(Math.abs), ...r.expected.map(Math.abs)) * 1.25;
  const line = (a) => { x.beginPath(); a.forEach((v, k) => x.lineTo((k / (a.length - 1)) * w, h / 2 - (v / top) * (h / 2))); x.stroke(); };
  x.strokeStyle = '#d3dfcf';
  for (let k = 26; k < w; k += 26) { x.beginPath(); x.moveTo(k, 0); x.lineTo(k, h); x.stroke(); }
  for (let k = (h / 2) % 26; k < h; k += 26) { x.beginPath(); x.moveTo(0, k); x.lineTo(w, k); x.stroke(); }
  x.lineJoin = 'round';
  x.strokeStyle = '#16242b'; x.lineWidth = 5; line(r.wave);
  x.strokeStyle = '#ffd23f'; x.lineWidth = 2.5; x.setLineDash([7, 7]); line(r.expected); x.setLineDash([]);
  x.font = '500 14px Bricolage, sans-serif'; x.fillStyle = '#16242b'; x.fillText('Solid: your scope. Dashed: what this circuit should give.', 12, h - 12);
}

function scale(host, r) {
  const max = Math.max(...r.scale.map((s) => s.high), r.reading) * 1.06;
  const p = (v) => `${(100 * v) / max}%`;
  const near = r.scale.filter((q) => !q.target).sort((a, b) => Math.abs(a.value - r.reading) - Math.abs(b.value - r.reading))[0];
  const target = r.scale.find((q) => q.target), low = near.value < target.value ? near : target;
  host.innerHTML = r.scale.map((q) => `<span class="band ${q.target ? 'target' : ''}" style="left:${p(q.low)};width:${p(q.high - q.low)}"></span>`).join('')
    + [target, near].map((q) => `<span class="tag ${q === low ? 'left' : ''}" style="left:${p(q.value)}">${esc(q.name.replace(/^the /, ''))}</span>`).join('')
    + `<span class="you" style="left:0"><b>${nice(r.reading)}</b></span>`;
  requestAnimationFrame(() => requestAnimationFrame(() => { host.querySelector('.you').style.left = p(r.reading); }));
}

// ---- spoken exam

export class Oral {
  constructor(lab, host, done) { this.lab = lab; this.host = host; this.done = done; this.at = 0; this.score = []; }

  async start(from) {
    this.questions = (await call(`tutor/${this.lab.key}/oral`, {})).questions;
    this.at = Math.max(0, this.questions.findIndex((q) => q.id === from));
    this.ask();
  }

  ask() {
    const q = this.questions[this.at];
    this.host.innerHTML = '';
    this.panel = el(`<div class="oral">
      <div class="count">${this.questions.map((_, k) => `<i class="${k < this.at ? 'was' : k === this.at ? 'is' : ''}"></i>`).join('')}</div>
      <form><textarea rows="2" maxlength="1200" aria-label="Your answer" placeholder="Press the yellow button and talk, or type here"></textarea>
      <button class="main" type="submit">That's my answer</button></form>
      <ul class="ideas" hidden></ul></div>`);
    this.host.append(this.panel);
    this.text = this.panel.querySelector('textarea');
    this.panel.querySelector('form').addEventListener('submit', (e) => { e.preventDefault(); this.answer(); });
    this.lab.tutor.say(q.q, { clip: q.voice, chips: [{ label: 'Leave the exam', run: () => this.leave() }] });
  }

  spoken(text) { // you can fix what the microphone misheard before it counts
    this.text.value = `${this.text.value} ${text}`.trim();
    this.lab.tutor.say('Here is what I heard. Fix it if I got a word wrong.', { quiet: true });
    this.text.focus();
    return true;
  }

  async answer() {
    const q = this.questions[this.at], b = this.panel.querySelector('button');
    b.disabled = true;
    this.lab.tutor.think('Listening for the ideas');
    try {
      const r = await call(`tutor/${this.lab.key}/oral`, { question: q.id, text: this.text.value });
      this.score[this.at] = r;
      const list = this.panel.querySelector('.ideas');
      list.hidden = false;
      list.innerHTML = r.ideas.map((i) => `<li class="${i.heard ? 'yes' : ''}">${i.heard ? esc(i.label) : 'One idea still missing'}</li>`).join('');
      const last = this.at === this.questions.length - 1;
      const next = { label: last ? 'Finish' : 'Next question', run: () => (last ? this.leave(true) : (this.at++, this.ask())) };
      this.lab.tutor.say(r.reply, { source: r.source, chips: [next, ...(r.done ? [] : [{ label: 'Show a good answer', run: () => { list.innerHTML = r.ideas.map((i) => `<li class="${i.heard ? 'yes' : ''}">${esc(i.label)}</li>`).join(''); this.lab.tutor.say(r.model, { chips: [next] }); } }])] });
      b.textContent = 'Answer again';
    } catch (e) { this.lab.tutor.say(e.message, { quiet: true }); }
    b.disabled = false;
  }

  leave(finished) {
    const ideas = this.score.filter(Boolean).flatMap((s) => s.ideas), heard = ideas.filter((i) => i.heard).length;
    if (ideas.length) {
      const k = this.score.findIndex((q) => q && !q.done);
      const idea = k < 0 ? '' : this.score[k].ideas.find((i) => !i.heard).label;
      this.lab.remember({ missing: idea ? { question: this.questions[k].id, idea: idea.toLowerCase() } : null });
      call(`tutor/${this.lab.key}/study`, { done: { explain: !idea, missing: idea } }).catch(() => {}); // Study picks it up next time
    }
    if (ideas.length) this.lab.log.push({ kind: 'oral', heard, of: ideas.length, missing: ideas.filter((i) => !i.heard).map((i) => i.label) });
    this.done();
    if (finished) this.lab.tutor.say(heard === ideas.length ? 'You explained every idea. You own this circuit.' : `You explained ${heard} of ${ideas.length} ideas. The rest are on your lab card.`);
  }
}

// ---- you against the neural network

export class Game {
  constructor(lab) { this.lab = lab; this.you = 0; this.net = 0; this.at = 0; }

  async start() {
    const g = (this.g = await call('tutor/game', { deal: true }));
    this.box = el(`<dialog class="game" aria-label="Beat the neural net">
      <header><h2>Beat the neural net</h2><p class="tally"><span>You <b>0</b></span><span>Network <b>0</b></span></p><button type="button" class="icon" aria-label="Close"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></header>
      <canvas></canvas><div class="choices">${g.choices.map((c) => `<button type="button" data-id="${esc(c.id)}">${esc(c.label)}</button>`).join('')}</div><div class="verdict"></div></dialog>`);
    document.body.append(this.box);
    this.box.showModal();
    this.box.querySelector('.icon').onclick = () => this.box.close();
    this.box.addEventListener('close', () => {
      if (this.at) this.lab.log.push({ kind: 'game', you: this.you, net: this.net, of: this.at });
      this.box.remove(); this.over = true;
    });
    this.box.querySelectorAll('[data-id]').forEach((b) => { b.onclick = () => this.guess(b); });
    this.round();
  }

  round() {
    const { box, g } = this;
    box.querySelector('.verdict').innerHTML = `<p>Wave ${this.at + 1} of ${g.rounds.length}. The gray line is the clean signal.</p>`;
    box.querySelectorAll('[data-id]').forEach((b) => { b.disabled = false; b.className = ''; });
    const r = g.rounds[this.at], c = box.querySelector('canvas'), t0 = performance.now(), at = this.at;
    const draw = (now) => {
      if (this.over || this.at !== at) return;
      const w = c.clientWidth, h = c.clientHeight, d = Math.min(2, devicePixelRatio);
      if (c.width !== w * d) { c.width = w * d; c.height = h * d; }
      const x = c.getContext('2d'), upto = Math.min(1, (now - t0) / 900);
      x.setTransform(d, 0, 0, d, 0, 0); x.clearRect(0, 0, w, h);
      x.strokeStyle = '#d3dfcf'; x.lineWidth = 1;
      for (let k = 0; k < w; k += 26) { x.beginPath(); x.moveTo(k, 0); x.lineTo(k, h); x.stroke(); }
      for (let k = h / 2 % 26; k < h; k += 26) { x.beginPath(); x.moveTo(0, k); x.lineTo(w, k); x.stroke(); }
      const line = (a, n) => { x.beginPath(); for (let k = 0; k < n; k++) x.lineTo((k / (a.length - 1)) * w, h / 2 - a[k] * h * 0.23); x.stroke(); };
      x.lineJoin = 'round'; x.strokeStyle = '#9fb0a8'; x.lineWidth = 1.75; line(r.reference, 256);
      x.strokeStyle = '#16242b'; x.lineWidth = 3.5; line(r.wave, Math.max(2, Math.round(256 * upto)));
      if (upto < 1) requestAnimationFrame(draw);
    };
    requestAnimationFrame(draw);
  }

  async guess(b) {
    const { box, g } = this;
    box.querySelectorAll('[data-id]').forEach((q) => { q.disabled = true; });
    let r;
    try { r = await call('tutor/game', { token: g.token, round: this.at, guess: b.dataset.id }); } catch (e) { notify(e.message); return; }
    b.classList.add(r.you ? 'right' : 'wrong');
    box.querySelector(`[data-id="${r.truth}"]`).classList.add('right');
    this.you += r.you; this.net += r.net;
    const v = box.querySelector('.verdict');
    v.innerHTML = `<div class="bars">${r.net_said.map((s) => `<div><span>${esc(s.label)}</span><i style="--w:${s.sure}"></i><b>${Math.round(s.sure * 100)}%</b></div>`).join('')}</div>`;
    await wait(700);
    const [you, net] = box.querySelectorAll('.tally b');
    you.textContent = this.you; net.textContent = this.net;
    this.at++;
    const done = this.at === g.rounds.length;
    const text = done ? (this.you > this.net ? 'You beat the network.' : this.you === this.net ? 'A draw. Not bad against a network trained on thousands of waves.' : 'The network wins this one. Rematch?') : '';
    const next = el(`<div class="next"><p>${esc(text)}</p><button type="button" class="main">${done ? 'Play again' : 'Next wave'}</button></div>`);
    next.querySelector('button').onclick = () => { if (done) { box.close(); new Game(this.lab).start(); } else this.round(); };
    v.append(next);
    next.querySelector('button').focus();
  }
}

// Two spoken sentences about this visit: what went well, and the one thing to do next.
export function debrief(lab) {
  const of = (k) => lab.log.filter((l) => l.kind === k), reads = of('reading'), oral = of('oral').at(-1), cases = of('fault'), drawn = of('guess');
  const proved = reads.find((r) => r.verdict === 'confirmed'), stuck = reads.at(-1)?.verdict;
  const good = proved ? `Your reading of ${nice(proved.reading)} ${proved.unit} really proves the output.`
    : cases.some((c) => c.right && c.proved) ? 'You solved a fault with proof, not luck.'
      : oral?.heard ? `You explained ${oral.heard} of ${oral.of} ideas out loud.`
        : drawn.length ? `You drew ${drawn.reduce((a, d) => a + d.good, 0)} outputs right before seeing them.`
          : of('lesson').length ? 'You finished the lesson.' : 'This card is still empty.';
  const next = oral?.missing.length ? `One idea is still missing: ${oral.missing[0].toLowerCase()}. Try the question again.`
    : stuck === 'undecided' ? 'Your last number fits two places. Change the circuit and measure again.'
      : stuck && !proved ? 'Your last reading did not come from the output yet. Move the probe and measure again.'
        : !reads.length ? 'Next, measure the output and type what your scope shows.'
          : !oral ? 'Next, explain it out loud. That is where most people find the gap.'
            : !cases.length ? 'Next, try to catch a fault with only two measurements.' : 'You are ready for the lab.';
  return `${good} ${next}`;
}

// ---- lab card

export function labCard(lab, name) {
  const { log } = lab, f = lab.sim.facts, reads = log.filter((l) => l.kind === 'reading');
  const oral = log.filter((l) => l.kind === 'oral').at(-1), game = log.filter((l) => l.kind === 'game').at(-1);
  const viva = log.filter((l) => l.kind === 'viva').at(-1), scopes = log.filter((l) => l.kind === 'scope');
  const faults = log.filter((l) => l.kind === 'fault'), guess = log.filter((l) => l.kind === 'guess').reduce((a, l) => ({ good: a.good + l.good, of: a.of + l.of }), { good: 0, of: 0 });
  const words = { confirmed: 'Proves the output', undecided: 'Proves nothing yet', elsewhere: 'Wrong place', off: 'Out of range' };
  const set = (s) => lab.lab.params.map((p) => `${p.label} ${nice(s[p.id], p.unit)}`).join(', ');
  const box = el(`<dialog class="card" aria-label="Lab card"><article>
    <header><h2>${esc(lab.lab.title)}</h2><p>${esc(name)}, ${new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })}</p></header>
    <section><h3>What I measured</h3>${reads.length ? `<table><tr><th>Reading</th><th>Circuit</th><th>What it showed</th></tr>${reads.map((r) => `<tr><td>${nice(r.reading)} ${r.unit}</td><td>${esc(set(r.settings))}</td><td>${words[r.verdict]}. ${esc(r.title)}</td></tr>`).join('')}</table>` : '<p>No readings yet. Open Check and type what your scope shows.</p>'}</section>
    <section><h3>What I can explain</h3>${oral ? `<p>${oral.heard} of ${oral.of} ideas, in my own words.${oral.missing.length ? ` Still to learn: ${esc(oral.missing.join('. '))}.` : ''}</p>` : '<p>Spoken exam not tried yet.</p>'}${guess.of ? `<p>Drawn before seeing it: ${guess.good} of ${guess.of} outputs right.</p>` : ''}${faults.length ? `<p>Fault cases: ${faults.filter((x) => x.right).length} of ${faults.length} solved, ${faults.filter((x) => x.right && x.proved).length} with proof.</p>` : ''}${viva ? `<p>Lab viva: ${esc(viva.names.map((n, k) => `${n} explained ${viva.heard[k]} ${viva.heard[k] === 1 ? 'idea' : 'ideas'}`).join(', '))}.${viva.left.length ? ` ${viva.left.length} still open.` : ''}</p>` : ''}${scopes.length ? `<p>Measured with cursors on the practice scope: ${esc([...new Map(scopes.map((x) => [x.name, x])).values()].map((x) => `${x.name} ${nice(x.value)} ${x.unit}`).join(', '))}.</p>` : ''}${game ? `<p>Waveform faults: I found ${game.you} of ${game.of}, the neural network ${game.net}.</p>` : ''}</section>
    <section><h3>In my own words</h3><textarea rows="3" maxlength="600" placeholder="I thought… I measured… I changed my mind because…"></textarea></section>
    <footer><p>Circuit now: ${esc(set(lab.settings()))}. ${esc(lab.sim.headline.label)} ${nice(lab.sim.headline.value)} ${lab.sim.headline.unit}, from ngspice.</p>
    <div><button type="button" data-close>Close</button><button type="button" class="main" data-print>Print or save as PDF</button></div></footer></article></dialog>`);
  const text = box.querySelector('textarea');
  text.value = lab.words || '';
  text.oninput = () => { lab.words = text.value; };
  document.body.append(box);
  box.showModal();
  box.querySelector('[data-close]').onclick = () => box.close();
  box.querySelector('[data-print]').onclick = () => print();
  box.addEventListener('close', () => box.remove());
  return f;
}

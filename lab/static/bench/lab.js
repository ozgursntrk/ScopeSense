// One circuit of a lab: the paper on top, the tools of the current mode below it, the tutor underneath.
// Every circuit has questions, a study session, sliders, a scope, readings and a report. The five taught
// ones also have games. In an exam only the questions, the readings and handing in are left.

import { Game, Oral, debrief, labCard } from './check.js';
import { Record, measureSheet, measureTray, prelabSheet, reportSheet, reportTray } from './desk.js';
import { HandCamera } from './hand.js';
import { math } from './math.js';
import { call, el, esc, nice, notify, wait } from './net.js';
import { Paper } from './paper.js';
import { Fault, Guess } from './play.js';
import { Fix, Scope } from './scope.js';
import { SoundBench } from './sound.js';
import { Study } from './study.js';
import { Viva } from './viva.js';
import { Recorder } from './voice.js';

const SHEETS = { prelab: [prelabSheet], measure: [measureSheet, measureTray], report: [reportSheet, reportTray] };
const SAYS = { // [practice, exam], and the recording
  prelab: [['These questions come before you build anything.', 'desk-prelab'], ['Answer these from what you know. One hint at most.', '']],
  measure: [["Type what you measured. I'll tell you if it fits.", 'desk-measure'], ['Type what you measured. I save it, and I say nothing about it.', '']],
  report: [['Write down what you found. The report collects your numbers.', 'desk-report'], ['When everything is in, hand it in.', '']],
};

// Which pages this circuit has, in the order of a real lab.
export function modesOf(shelf, meta, lab) {
  const exam = shelf.mode === 'exam' && !shelf.released, questions = meta.asks ? [['prelab', exam ? 'Questions' : 'Prelab']] : [], measure = meta.count ? [['measure', 'Measure']] : [];
  if (exam) return [...questions, ...measure, ['report', 'Hand in']];
  if (!lab.sim) return [...questions, ...measure, ['report', 'Report']];
  return [...questions, ['study', 'Study'], ['try', 'Try'], ...(lab.scope ? [['scope', 'Scope']] : []), ...(meta.taught ? [['play', 'Play']] : []), ...measure, ['report', 'Report']];
}
const HAND = { // what the tutor says when you become the signal, then when the camera finds you
  any: ['You are the signal now. Move up and down, and watch the output.', 'I can see your hand. Move it slowly, from the bottom to the top.'],
  'rc-lowpass': ['You are the signal now. Move slowly, then a little faster. Watch what gets through.', 'I can see your hand. Slow first, then fast.'],
  'diode-halfwave': ['You are the signal now. Try to pull the output below zero.', 'I can see your hand. Now pull it down, below zero.'],
  'bridge-reservoir': ['You are the signal now. Pump it up and down. Every push tops up the tank.', 'I can see your hand. Pump it, then stop and watch the tank drain.'],
  'bjt-bias': ['Your hand holds the base now. Find the spot where the output gets stuck.', 'I can see your hand. Raise it slowly until the output sticks.'],
  'opamp-integrator': ['You are the signal now. Hold still above zero, and watch the output run away.', 'I can see your hand. Hold it still, a little above the middle.'],
};
const VOICE = {
  'rc-lowpass': "Let's send a voice through the filter. Listen to the letter S.",
  'diode-halfwave': "Let's send a voice through the diode. Half of it goes missing.",
  'bjt-bias': "Let's send a voice through the transistor. Move the bias and hear it break.",
  'opamp-integrator': "Let's send a voice through the integrator. It keeps the hum and loses the hiss.",
};
const CHIPS = {
  'rc-lowpass': ['Why is the output late?', 'Double the resistor', 'Find a cutoff of 500 Hz'],
  'diode-halfwave': ['Why the gap at the top?', 'Set the input to 2 volts', 'How do I smooth it?'],
  'bridge-reservoir': ['Why four diodes?', 'Double the capacitor', 'Find a ripple of 1 volt'],
  'bjt-bias': ['Why does the output fall?', 'Make the output 6 volts', 'What is saturation?'],
  'opamp-integrator': ['Why a ramp?', 'What is a virtual ground?', 'Double the frequency'],
};
const ICON = {
  play: '<svg viewBox="0 0 24 24"><path d="M8 5l11 7-11 7z"/></svg>',
  pause: '<svg viewBox="0 0 24 24"><path d="M8 5v14M16 5v14"/></svg>',
  back: '<svg viewBox="0 0 24 24"><path d="M17 5l-9 7 9 7zM6 5v14"/></svg>',
  next: '<svg viewBox="0 0 24 24"><path d="M7 5l9 7-9 7zM18 5v14"/></svg>',
  close: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
};

export class LabView {
  constructor(lab, { shelf, meta, tutor, name, game }) {
    this.lab = lab; this.shelf = shelf; this.meta = meta; this.key = lab.key; this.tutor = tutor; this.name = name; this.hasGame = game;
    this.exam = shelf.mode === 'exam' && !shelf.released; this.taught = meta.taught; this.hasScope = lab.scope;
    this.sim = lab.sim; this.log = []; this.mode = null; this.lessonAt = 0; this.told = new Set();
    this.values = Object.fromEntries(lab.params.map((p) => [p.id, p.nominal]));
    this.modes = modesOf(shelf, meta, lab);
    this.record = new Record(this);
    this.node = el(`<section class="lab" data-key="${lab.key}">
      <div class="stage"><div class="sheet"></div>
        <p class="head"><span></span><b></b></p>
        <p class="pace"></p>
        <button type="button" class="run" hidden>Let it run</button>
        <canvas class="cam" width="264" height="198" hidden></canvas></div>
      <div class="tray"></div></section>`);
    this.stage = this.node.querySelector('.stage'); this.tray = this.node.querySelector('.tray');
    this.run = this.node.querySelector('.run'); this.cam = this.node.querySelector('.cam');
    this.run.onclick = () => this.paper.release();
  }

  mount(mode, hush = false) {
    this.hush = hush;
    this.paper = new Paper(this.node.querySelector('.sheet'), this.lab, {
      onPart: (part) => this.card(part),
      onHold: (on) => { this.run.hidden = !on; },
    });
    this.tutor.scene = this;
    this.tutor.input.placeholder = this.exam ? 'Ask for a hint' : 'Ask anything';
    this.tutor.level = this.tutor.level || 'simple';
    if (this.sim) this.meter = setInterval(() => this.head(), 120);
    this.go(mode, true);
    this.hush = false;
  }

  leave() {
    clearInterval(this.meter);
    this.stopLesson(); this.endGame(); this.closeScope(); this.closeSheet(); this.quiet(); this.closeMath();
    this.paper.destroy();
    this.tutor.scene = null;
    this.tutor.stop();
  }

  settings() { return this.values; }

  // ---- numbers

  async set(values, { keepOld = false } = {}) {
    this.values = { ...this.values, ...values };
    const ask = (this.asking = {});
    const sim = await call(`tutor/${this.key}/simulate`, { settings: this.values });
    if (this.asking !== ask) return;
    this.values = sim.settings; this.sim = sim;
    this.paper.show(sim, sim.settings, { keepOld });
    if ((this.key === 'bjt-bias' && this.paper.mode !== 'generator') || (this.lab.generic && this.paper.mode === 'hand')) await this.needTransfer();
    this.sound?.rewire();
    this.scope?.refresh().catch((e) => notify(e.message));
    this.syncSliders(); this.head();
    if (this.mathBox) this.fillMath();
  }

  get handy() { return !this.lab.generic || this.lab.handy; }

  async needTransfer() { this.paper.transfer = await call(`tutor/${this.key}/transfer`, { settings: this.values }); }

  head() {
    const [label, value] = this.stage.querySelector('.head').children, p = this.paper;
    if (p.mode === 'generator') {
      const h = this.sim.headline;
      label.textContent = h.label;
      this.shown = this.shown === undefined ? h.value : this.shown + (h.value - this.shown) * 0.5;
      if (Math.abs(this.shown - h.value) < 0.004 * Math.max(1, Math.abs(h.value))) this.shown = h.value;
      value.textContent = `${(+this.shown).toFixed(2)} ${h.unit}`;
    } else if (p.mode === 'guess' || p.mode === 'scope' || p.mode === 'desk') {
      label.textContent = ''; value.textContent = '';
    } else if (p.mode === 'mystery') {
      label.textContent = p.probing ? p.probing.name : ''; value.textContent = p.probing ? p.probing.shows : '';
    } else if (p.mode === 'sound') {
      label.textContent = 'You hear it';
      value.textContent = this.sound?.wet === false ? 'before the circuit' : 'after the circuit';
    } else if (this.key === 'rc-lowpass') {
      const s = p.swing();
      label.textContent = 'Getting through';
      value.textContent = s.in > 0.25 ? `${Math.min(100, Math.round((100 * s.out) / s.in))}%` : '…';
    } else {
      const s = p.current();
      label.textContent = this.key === 'bjt-bias' && s.out - s.e < 0.3 && s.i > 0.1 ? 'Stuck at' : this.key === 'bjt-bias' ? 'Collector' : 'Output';
      value.textContent = `${this.key === 'opamp-integrator' && s.out < -0.005 ? '−' : ''}${Math.abs(s.out).toFixed(2)} V`;
    }
    const slow = p.slowed;
    this.stage.querySelector('.pace').textContent = p.mode === 'sound' ? 'Real speed' : p.mode === 'guess' || p.mode === 'mystery' || p.mode === 'scope' || p.mode === 'desk' || (this.lab.generic && !this.lab.moving) ? '' : (this.key === 'bjt-bias' && p.mode === 'generator') || (this.lab.generic && p.mode === 'hand') ? '' : `Slowed ${(+slow.toPrecision(2)).toLocaleString('en-US')} times`;
  }

  // ---- modes

  // The first page to open: the lesson if there is one, the sliders if not, the questions in an exam.
  get front() { return this.modes.find(([id]) => id === 'study')?.[0] || this.modes[0][0]; }

  go(mode, first = false) {
    if (mode === 'learn' || !this.modes.some(([id]) => id === mode)) mode = this.front;
    if (mode === this.mode) return;
    const played = ['play', 'study'].includes(this.mode) && Object.entries(this.values).some(([id, v]) => v !== this.lab.params.find((p) => p.id === id).nominal);
    this.stopLesson(); this.endGame(); this.closeScope(); this.closeSheet(); this.quiet(); this.oral?.stop?.(); this.oral = null; this.closeCard(); this.study?.leave();
    if (played) this.perform([{ reset: true }]);
    this.paper.point(null); this.paper.forget(); this.paper.release();
    this.mode = mode;
    this.node.dataset.mode = mode;
    this.onMode?.(mode);
    const desk = SHEETS[mode];
    if (desk) this.paper.setMode('desk');
    const swap = () => {
      this.tray.innerHTML = '';
      if (this.mode !== mode) return;
      if (desk) this.openSheet(mode);
      else this.tray.append(mode === 'study' ? (this.study ||= new Study(this)).tray() : mode === 'try' ? this.tryTray() : mode === 'scope' ? this.scopeTray() : this.playTray());
    };
    const hush = this.hush, enter = () => { swap(); if (mode === 'study' && this.mode === mode) this.study.open(hush).catch((e) => notify(e.message)); };
    if (document.startViewTransition && !first) { const t = document.startViewTransition(enter); t.ready.catch(() => {}); t.finished.catch(() => {}); } else enter();
    if (this.hush) { this.told.add(mode); if (mode === 'scope') { this.quietScope = true; this.openScope(); } } // the tutor is about to say something else
    else if (desk) {
      const [say, clip] = SAYS[mode][this.exam ? 1 : 0];
      this.tutor.say(this.record.closed ? this.gone : say, { clip, quiet: this.exam || this.told.has(mode), chips: this.exam ? [] : this.chips() });
      this.told.add(mode);
    } else if (mode === 'try') this.tutor.say(this.taught || this.told.has('try') ? 'Drag a slider, or tell me what to change.' : this.lab.question, { quiet: true, chips: this.chips() }), this.told.add('try');
    else if (mode === 'scope') this.openScope();
    else if (mode === 'play') this.tutor.say('Three ways to find out if you really get it.', { clip: 'play', quiet: this.told.has('play'), chips: [] }), this.told.add('play');
  }

  // ---- the sheets for questions, readings and the report

  async openSheet(mode) {
    this.closeSheet();
    const box = (this.sheet = el(`<article class="desk ${mode}" aria-busy="true"></article>`)), [fill, tray] = SHEETS[mode];
    this.stage.append(box);
    try {
      await fill(this, box);
      if (this.sheet !== box) return;
      if (tray) this.tray.replaceChildren(tray(this));
      if (this.record.closed) this.tutor.say(this.gone, { quiet: true, chips: [] });
    } catch (e) { box.textContent = e.message; }
    box.removeAttribute('aria-busy');
  }

  get gone() { return this.exam ? 'This exam is handed in.' : 'The results are out. Compare your values with the expected ones.'; }

  closeSheet() { this.saveNotes?.(); this.saveNotes = null; this.sheet?.remove(); this.sheet = null; this.node.classList.remove('answers'); }

  // A right number can still come from the wrong wire. The five taught circuits know when.
  async proves(i, r) {
    const change = Object.entries(this.values).some(([id, v]) => v !== this.lab.params.find((p) => p.id === id).nominal);
    if (!this.taught || i !== this.lab.reading || change) { this.tutor.say('Right. That fits.', { quiet: true, chips: this.chips() }); return; }
    const c = await call(`tutor/${this.key}/check`, { reading: Math.abs(r.value), settings: {} }).catch(() => null);
    if (!c) return;
    Object.assign(this.log.at(-1), c);
    this.paper.point(c.part);
    this.tutor.say(`${c.title} ${c.say}`, { chips: c.next ? [{ label: c.next.label, run: () => this.prove(c.next) }, ...this.chips().slice(0, 1)] : this.chips() });
  }

  async prove({ param, value }) {
    this.go('try');
    await this.set({ [param]: value }, { keepOld: true });
    this.tutor.say('Now the two are easy to tell apart. Measure again, here or on your bench.', { quiet: true, chips: this.chips() });
  }

  onHandIn() { this.record.data = null; const mode = this.mode; this.mode = null; this.onProgress?.(); this.go(mode, true); }

  showCard() { labCard(this, this.name); this.tutor.say(debrief(this), { chips: this.chips() }); }

  // Something the last answer makes possible, offered once.
  takeOffer() { const p = this.pending; this.pending = null; return p ? [p] : []; }

  chips() {
    return CHIPS[this.key] || this.lab.chips || [];
  }

  // ---- learn

  learnTray() {
    const t = el(`<div class="learn"><div class="deck">
        <button type="button" class="icon" data-go="-1" aria-label="Previous step">${ICON.back}</button>
        <button type="button" class="icon big" data-play aria-label="Play the lesson">${ICON.play}</button>
        <button type="button" class="icon" data-go="1" aria-label="Next step">${ICON.next}</button></div>
      <div class="dots"></div>
      <div class="level" role="group" aria-label="How to explain it"><button type="button" data-level="simple">Plain words</button><button type="button" data-level="engineer">Engineer</button><button type="button" data-level="podcast">Two voices</button></div>
      <button type="button" data-math>Show the math</button></div>`);
    t.querySelector('[data-play]').onclick = () => (this.playing ? this.pause() : this.play());
    t.querySelectorAll('[data-go]').forEach((b) => { b.onclick = () => this.jump(Number(b.dataset.go)); });
    t.querySelectorAll('[data-level]').forEach((b) => { b.onclick = () => this.setLevel(b.dataset.level); });
    t.querySelector('[data-math]').onclick = () => this.openMath();
    this.dots = t.querySelector('.dots');
    this.playButton = t.querySelector('[data-play]');
    this.levels = t.querySelectorAll('[data-level]');
    this.levels.forEach((b) => b.setAttribute('aria-pressed', b.dataset.level === this.tutor.level));
    if (!this.taught) t.querySelectorAll('.level, [data-math]').forEach((n) => n.remove()); // one way to tell it
    this.script().then(() => this.drawDots()).catch((e) => notify(e.message));
    return t;
  }

  async script() {
    const level = this.taught ? this.tutor.level : 'simple';
    if (this.steps?.level !== level) {
      const { steps } = await call(`tutor/${this.key}/lesson`, { level });
      this.steps = steps; this.steps.level = level;
    }
    return this.steps;
  }

  drawDots() {
    if (!this.dots?.isConnected) return;
    this.dots.innerHTML = this.steps.map((s, k) => `<button type="button" aria-label="Step ${k + 1} of ${this.steps.length}" class="${k < this.lessonAt ? 'was' : k === this.lessonAt ? 'is' : ''}"></button>`).join('');
    [...this.dots.children].forEach((b, k) => { b.onclick = () => { this.lessonAt = k; this.play(); }; });
  }

  async setLevel(level) {
    this.tutor.level = level;
    this.levels.forEach((b) => b.setAttribute('aria-pressed', b.dataset.level === level));
    const was = this.playing;
    this.stopLesson();
    await this.script();
    this.lessonAt = Math.min(this.lessonAt, this.steps.length - 1);
    if (level === 'podcast') this.lessonAt = 0;
    this.drawDots();
    if (was || level === 'podcast') this.play();
  }

  jump(by) {
    this.lessonAt = Math.max(0, Math.min((this.steps?.length || 1) - 1, this.lessonAt + by));
    this.play();
  }

  playIcon(on) {
    this.playing = on;
    if (!this.playButton?.isConnected) return;
    this.playButton.innerHTML = on ? ICON.pause : ICON.play;
    this.playButton.setAttribute('aria-label', on ? 'Pause the lesson' : 'Play the lesson');
  }

  async play() {
    if (!this.lab.lesson) { this.tutor.say('This circuit has no lesson yet. Ask me anything about it, or try the sliders.', { quiet: true, chips: this.chips() }); return; }
    if (this.mode !== 'study') { this.hush = true; this.go('study', true); this.hush = false; await wait(0); }
    if (this.study.at !== 'lesson') await this.study.show('lesson', { hush: true });
    this.study.prepare();
    const turn = (this.lesson = {}), live = () => this.lesson === turn;
    const steps = await this.script();
    if (!live()) return;
    this.quiet(false);
    this.playIcon(true);
    for (; this.lessonAt < steps.length; this.lessonAt++) {
      const s = steps[this.lessonAt];
      this.drawDots();
      if (!s.do.some((a) => a.point)) this.paper.point(null);
      this.paper.setMode('generator');
      await this.perform(s.do, { lesson: true });
      if (!live()) return;
      const told = await this.tutor.say(s.say, { who: s.who, clip: s.voice || s.clips?.say, chips: s.ask ? [] : [{ label: 'Wait, why?', ask: `Why? You just said: ${s.say}` }] });
      if (!live() || !told) return;
      if (s.ask) {
        const pick = await new Promise((r) => {
          this.tutor.offer(s.ask.choices.map((label, k) => ({ label, run: () => r(k) })));
          this.answerBy = (text) => { const k = closest(text, s.ask.choices); if (k >= 0) r(k); return k >= 0; };
        });
        this.answerBy = null;
        if (!live()) return;
        const right = pick === s.ask.right;
        if (!(await this.tutor.say(right ? s.ask.yes : s.ask.no, { clip: this.taught ? `${this.key}-${s.id}-${right ? 'yes' : 'no'}` : s.ask.clips?.[right ? 'yes' : 'no'], chips: [] })) || !live()) return;
      }
      await wait(s.who ? 120 : 450);
      if (!live()) return;
    }
    this.lessonAt = 0;
    this.playIcon(false);
    this.log.push({ kind: 'lesson' });
    this.remember({ lesson: true });
    this.study.did.lesson = true; this.study.track();
    this.tutor.offer([{ label: 'Next step', run: () => this.study.next() }, ...(this.handy ? [{ label: 'Be the signal', run: () => { this.go('try'); this.source('hand'); } }] : []), { label: 'Show me on a scope', run: () => this.go('scope') }]);
  }

  pause() { this.stopLesson(); this.tutor.stop(); this.tutor.offer([{ label: 'Continue the lesson', run: () => this.play() }, ...this.chips().slice(0, 2)]); }

  stopLesson() { this.lesson = null; this.answerBy = null; this.playIcon(false); }

  // The student cut in. The lesson waits exactly where it was.
  onAsk(sure = false) {
    if (this.scope?.playing) { this.scope.playing = null; this.scope.reach(null); }
    if (!this.playing || (this.answerBy && !sure)) return; // the lesson is waiting for an answer
    this.cutIn = true;
    this.stopLesson(); this.tutor.stop(); this.paper.hold();
    this.tutor.offer([{ label: 'Back to the lesson', run: () => { this.paper.release(); this.play(); } }]);
  }

  // Words that answer the lesson's own question, typed or spoken.
  onAnswer(text) { return this.answerBy?.(text) || this.study?.heard(text) || false; }

  closest(text, choices) { return closest(text, choices); }

  onSpoken(text) { return this.oral ? this.oral.spoken(text) : false; }

  get handsFree() { return !!this.oral?.handsFree; }

  onAnswered() {
    if (!this.cutIn || this.playing) return;
    this.cutIn = false;
    this.tutor.offer([{ label: 'Back to the lesson', run: () => { this.paper.release(); this.play(); } }, ...this.chips().slice(0, 1)]);
  }

  // ---- try

  tryTray() {
    const bjt = this.key === 'bjt-bias';
    const sources = this.lab.generic ? (this.lab.handy ? [['generator', 'Generator'], ['hand', 'Your hand']] : []) : [['generator', bjt ? 'At rest' : 'Generator'], ...(bjt ? [['wiggle', 'Small signal']] : []), ['hand', 'Your hand'], ...(VOICE[this.key] ? [['voice', 'A voice']] : [])];
    const t = el(`<div class="try">
      ${!sources.length ? '' : `<div class="sources" role="group" aria-label="Where the signal comes from">${sources.map(([id, n]) => `<button type="button" data-source="${id}" aria-pressed="${id === 'generator'}">${n}</button>`).join('')}</div>`}
      <div class="sliders">${this.lab.params.map((p) => this.slider(p)).join('')}</div>
      <div class="extra"></div></div>`);
    t.querySelectorAll('[data-source]').forEach((b) => { b.onclick = () => this.source(b.dataset.source); });
    this.extra = t.querySelector('.extra');
    this.wireSliders(t);
    this.usualExtra();
    return t;
  }

  usualExtra() {
    this.extra.innerHTML = '';
    const reset = el('<button type="button">Reset</button>');
    reset.onclick = () => this.perform([{ reset: true }]);
    const m = el('<button type="button">Show the math</button>');
    m.onclick = () => this.openMath();
    this.extra.append(reset);
    if (!this.lab.generic) this.extra.append(m);
  }

  slider(p) {
    const at = (Math.log(this.values[p.id] / p.low) / Math.log(p.high / p.low)) * 1000;
    return `<label class="slider" data-param="${p.id}"><span>${esc(p.label)}</span><output>${nice(this.values[p.id], p.unit)}</output><input type="range" min="0" max="1000" value="${at}" aria-label="${esc(p.label)}" aria-valuetext="${nice(this.values[p.id], p.unit)}"></label>`;
  }

  wireSliders(root) {
    root.querySelectorAll('.slider').forEach((s) => {
      const p = this.lab.params.find((q) => q.id === s.dataset.param), input = s.querySelector('input');
      let busy = false, queued = null, first = true;
      const push = async (v) => {
        if (busy) { queued = v; return; }
        busy = true;
        try { await this.set({ [p.id]: v }, { keepOld: first && this.paper.mode === 'generator' }); first = false; } catch (e) { notify(e.message); }
        busy = false;
        if (queued !== null) { const q = queued; queued = null; push(q); }
      };
      input.addEventListener('pointerdown', () => { first = true; });
      input.addEventListener('input', () => {
        s.classList.add('hot');
        const v = +(p.low * (p.high / p.low) ** (input.value / 1000)).toPrecision(3);
        s.querySelector('output').textContent = nice(v, p.unit);
        push(v);
      });
      input.addEventListener('change', () => s.classList.remove('hot'));
      input.addEventListener('focus', () => this.paper.point(p.part));
      input.addEventListener('blur', () => this.paper.point(null));
    });
  }

  syncSliders() {
    this.node.querySelectorAll('.slider:not(.hot)').forEach((s) => {
      const p = this.lab.params.find((q) => q.id === s.dataset.param), v = this.values[p.id], i = s.querySelector('input');
      i.value = (Math.log(v / p.low) / Math.log(p.high / p.low)) * 1000;
      i.setAttribute('aria-valuetext', nice(v, p.unit));
      s.querySelector('output').textContent = nice(v, p.unit);
    });
  }

  async source(id) {
    if (this.mode !== 'try') this.go('try', true);
    this.quiet(false);
    this.tray.querySelectorAll('[data-source]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.source === id));
    this.node.dataset.source = id;
    if (id === 'generator') { this.paper.setMode('generator'); this.usualExtra(); return; }
    if (id === 'voice' && !VOICE[this.key]) { this.source('hand'); return; }
    if (this.key === 'bjt-bias' || (this.lab.generic && id === 'hand')) await this.needTransfer();
    if (id === 'wiggle') { this.paper.setMode('wiggle'); this.usualExtra(); this.tutor.say('A small wiggle on the base becomes a big one at the collector, upside down.', { chips: this.chips() }); return; }
    if (id === 'hand') {
      this.paper.setMode('hand');
      const b = el('<button type="button" class="main">Use my camera</button>');
      b.onclick = () => this.camera(b);
      this.extra.innerHTML = '';
      this.extra.append(b);
      this.tutor.say((HAND[this.key] || HAND.any)[0], { clip: `${HAND[this.key] ? this.key : 'any'}-hand`, chips: this.chips() });
      return;
    }
    this.voiceSource();
  }

  async camera(b) {
    if (this.eye) { this.eye.stop(); this.eye = null; this.paper.camera = false; this.cam.hidden = true; b.textContent = 'Use my camera'; return; }
    b.disabled = true; b.textContent = 'Starting the camera';
    const eye = new HandCamera(this.cam, (y, seen) => {
      this.cam.classList.toggle('lost', !seen);
      if (!eye.seen) return;
      if (!eye.found1) {
        eye.found1 = true;
        this.tutor.say((HAND[this.key] || HAND.any)[1], { chips: this.chips() });
      }
      this.paper.setHand(y);
    });
    try {
      await eye.start();
      this.eye = eye; this.paper.camera = true; this.cam.hidden = false; b.textContent = 'Back to the mouse';
      if (!eye.found1) this.tutor.say('Hold one open hand up to the camera, then move it up and down. The picture stays on this computer.', { quiet: true, chips: this.chips() });
    } catch (e) { eye.stop(); this.tutor.say(e.message, { quiet: true }); b.textContent = 'Use my camera'; }
    b.disabled = false;
  }

  async voiceSource() {
    this.paper.setMode('sound');
    this.paper.history = [];
    this.sound = new SoundBench(this.paper);
    this.extra.innerHTML = '';
    const ab = el(`<div class="ab" role="group" aria-label="What you hear"><button type="button" data-wet="0" aria-pressed="false">Before the circuit</button><button type="button" data-wet="1" aria-pressed="true">After</button></div>`);
    const rec = el('<button type="button" class="main">Record my voice</button>');
    ab.querySelectorAll('button').forEach((b) => { b.onclick = () => { ab.querySelectorAll('button').forEach((q) => q.setAttribute('aria-pressed', q === b)); this.sound.hear(b.dataset.wet === '1'); }; });
    let r = null;
    rec.onclick = async () => {
      if (r) {
        const done = r;
        r = null;
        rec.textContent = 'Record again';
        this.sound?.play(await done.stop());
        return;
      }
      this.sound.stop(); this.tutor.stop();
      const mic = new Recorder();
      try { await mic.start(() => {}, 6); } catch (e) { notify(e.message); return; }
      r = mic;
      mic.onLimit = () => rec.click();
      rec.textContent = 'Stop and listen';
    };
    this.extra.append(rec, ab);
    const s = this.sound;
    const buffer = await s.load('/static/bench/voice/sample.mp3').catch(() => null);
    await this.tutor.say(VOICE[this.key], { clip: `${this.key}-voice`, chips: this.chips() });
    if (this.sound === s && buffer && !s.playing && !r) { s.play(buffer); s.hear(true); }
  }

  quiet(resetMode = true) { // stop camera and sound
    this.eye?.stop(); this.eye = null; this.cam.hidden = true;
    if (this.paper) this.paper.camera = false;
    this.sound?.close(); this.sound = null;
    if (resetMode && this.paper) this.paper.setMode('generator');
    delete this.node.dataset.source;
  }

  // ---- scope

  scopeTray() {
    const t = el(`<div class="bench"><p>Watch me measure</p><div class="measures"></div>
      <button type="button" data-fix>Mess it up, I'll fix it</button>
      <div class="wire"><button type="button" data-wire aria-pressed="false">Show the commands</button><code hidden></code></div></div>`);
    t.querySelector('[data-fix]').onclick = () => this.startFix();
    const code = t.querySelector('code'), b = t.querySelector('[data-wire]');
    b.setAttribute('aria-pressed', !!this.showWire); code.hidden = !this.showWire;
    b.onclick = () => { this.showWire = !this.showWire; b.setAttribute('aria-pressed', this.showWire); code.hidden = !this.showWire; };
    code.title = 'The same move on a real Rigol DS1000Z';
    code.textContent = this.lastWire || ':RUN';
    this.onCommand = (line) => { this.lastWire = line; code.textContent = line; };
    this.scope?.ready.then(() => this.fillMeasures(t));
    return t;
  }

  fillMeasures(t) {
    const host = t.querySelector('.measures');
    host.replaceChildren(...(this.scope?.measures || []).map((m) => { const b = el(`<button type="button">${esc(m.label)}</button>`); b.onclick = () => this.scope.measure(m.id); return b; }));
  }

  async openScope({ silent = false } = {}) {
    if (this.scope) return this.scope;
    if (this.key === 'bjt-bias') await this.needTransfer();
    this.paper.setMode('scope');
    const s = (this.scope = new Scope(this));
    s.ready = s.mount();
    s.ready.then(() => { const t = this.tray.querySelector('.bench'); if (t) this.fillMeasures(t); }).catch((e) => notify(e.message));
    if (this.quietScope || silent) { this.quietScope = false; return s; }
    if (this.told.has('scope')) this.scopeChips();
    else {
      this.told.add('scope');
      this.tutor.say('This is how a scope wakes up. Should I set it up, or will you?', { clip: 'scope-open', chips: [{ label: 'Set it up for me', run: () => s.measure('setup') }, { label: "What's wrong with it?", ask: "What's wrong with my picture?" }, 'What does the trigger do?'] });
    }
    return s;
  }

  scopeChips(book) {
    const first = this.scope?.measures?.[1];
    this.tutor.offer([...(book ? [book] : []), ...(first ? [{ label: `Measure ${first.label.toLowerCase()}`, run: () => this.scope.measure(first.id) }] : []), "What's wrong with my picture?", 'What does the trigger do?']);
  }

  scopeSaid(id, plan) { // the last sentence of a measurement, with the number from the cursors
    if (this.scope?.fix) { this.scope.fix.next(); this.tutor.say(plan.say, { clip: plan.clips?.say, chips: [] }); return; }
    this.tutor.say(plan.say, { clip: plan.clips?.say });
    this.scopeChips(this.bookable(plan.result));
  }

  // A number from the practice scope can go straight into the readings.
  bookable(found) {
    const metric = { Vpp: 'vpp' }[found?.unit];
    if (!metric) return null;
    return { label: `Write ${found.value} ${found.unit} down`, run: () => { this.noted = [metric, found.value]; this.go('measure'); } };
  }

  scopeState() { return this.mode === 'scope' && this.scope?.s ? this.scope.s : undefined; }

  async withScope(run) {
    if (this.mode !== 'scope') { this.quietScope = true; this.told.add('scope'); this.go('scope', true); }
    const s = this.scope || (await this.openScope({ silent: true }));
    await s.ready;
    if (this.scope === s) await run(s);
  }

  startFix() {
    this.withScope(async (s) => {
      this.tutor.stop(); s.playing = null;
      const fix = new Fix(s, this.tray, (finished, total) => {
        this.tray.replaceChildren(this.scopeTray());
        this.tutor.say(finished ? (total === 3 ? 'Three out of three. You can drive a scope.' : 'Good practice. The next one will be easier.') : 'What next?', { quiet: !finished, clip: total === 3 ? 'scope-fix-all' : 'scope-fix-some' });
        this.scopeChips();
      });
      await fix.start();
    }).catch((e) => notify(e.message));
  }

  closeScope() { this.scope?.destroy(); this.scope = null; }

  // ---- play

  playTray() {
    const t = el(`<div class="play">
      <button type="button" data-guess><b>Draw your guess</b><span>You draw the output. Then the circuit does.</span></button>
      <button type="button" data-fault><b>Find the fault</b><span>One hidden fault, two measurements.</span></button>
      ${this.hasGame ? '<button type="button" data-net><b>Beat the neural net</b><span>Five broken waves. You against PyTorch.</span></button>' : ''}</div>`);
    t.querySelector('[data-guess]').onclick = () => this.startGuess();
    t.querySelector('[data-fault]').onclick = () => this.startFault();
    t.querySelector('[data-net]')?.addEventListener('click', () => this.startGame());
    return t;
  }

  openGame(Kind) {
    if (this.mode !== 'play') { this.told.add('play'); this.go('play', true); }
    this.endGame(); this.tutor.stop(); this.paper.point(null); this.paper.release();
    this.match = new Kind(this, this.tray, () => {
      this.match = null;
      this.paper.point(null); this.paper.onPen = null; this.paper.setMode('generator');
      this.tray.replaceChildren(this.playTray());
      this.perform([{ reset: true }]);
      this.tutor.say('What next?', { quiet: true, chips: [{ label: 'Quiz me', run: () => this.startOral() }] });
    });
    this.node.dataset.match = Kind === Guess ? 'guess' : 'fault';
    this.match.start().catch((e) => { notify(e.message); this.match?.leave(); });
  }

  startGuess() { this.openGame(Guess); }

  startFault() {
    const go = () => this.openGame(Fault);
    if (this.lab.params.some((p) => this.values[p.id] !== p.nominal)) this.perform([{ reset: true }]).then(go); else go();
  }

  endGame() { if (this.match) { this.match.stop(); this.match = null; this.paper.onPen = null; } delete this.node.dataset.match; }

  // What this student did here before. Kept in this browser only, and easy to forget.
  recall() { try { return JSON.parse(localStorage.getItem(`bench:${this.name}:${this.key}`)) || {}; } catch { return {}; } }

  remember(more) { try { localStorage.setItem(`bench:${this.name}:${this.key}`, JSON.stringify({ ...this.recall(), ...more })); } catch { /* private window */ } }

  startOral(from) {
    if (this.mode !== 'report') { this.told.add('report'); this.go('report', true); }
    const box = el('<div class="oralbox"></div>');
    this.closeSheet(); this.paper.setMode('generator'); this.tray.replaceChildren(box);
    this.oral = new Oral(this, box, () => { this.oral = null; this.backToReport(); });
    this.oral.start(typeof from === 'string' ? from : null).catch((e) => notify(e.message));
  }

  startViva() {
    if (this.mode !== 'report') { this.told.add('report'); this.go('report', true); }
    this.tutor.stop();
    this.closeSheet(); this.paper.setMode('generator');
    this.oral = new Viva(this, this.tray, () => { this.oral = null; this.backToReport(); });
    this.oral.open();
  }

  backToReport() { if (this.mode === 'report') { this.paper.setMode('desk'); this.openSheet('report'); } }

  startGame() { this.tutor.stop(); new Game(this).start().catch((e) => notify(e.message)); }

  // ---- things the tutor and the lessons can do

  async perform(actions, { lesson = false } = {}) {
    let keepOld = false, handled = false;
    for (const a of actions) {
      if (a.mode) {
        this.hush = true; this.go(a.mode, !!a.step); this.hush = false; handled ||= 'moved';
        if (a.step) { handled = true; await this.study.ready; if (this.study.steps[a.step]) await this.study.show(a.step); }
      }
      if (a.book) this.pending = { label: 'Write it down', run: () => { this.noted = a.book; this.go('measure'); } };
      if (a.build) this.paper.build();
      if (a.ghost) keepOld = true;
      if (a.point) this.paper.point(a.point, a.note);
      if (a.set) { if (this.paper.held) this.paper.release(); await this.set(a.set, { keepOld }).catch((e) => notify(e.message)); }
      if (a.reset) {
        this.paper.forget(); this.paper.release(); if (!lesson) this.paper.point(null);
        await this.set(Object.fromEntries(this.lab.params.map((p) => [p.id, p.nominal]))).catch((e) => notify(e.message));
      }
      if (a.hold) { this.paper.release(); this.paper.hold(a.hold); }
      if (a.play) this.paper.release();
      if (a.wiggle && this.key === 'bjt-bias') { await this.needTransfer(); this.paper.setMode('wiggle'); }
      if (a.math) this.openMath();
      if (a.offer) this.pending = { label: a.offer.label, run: () => this.prove(a.offer) };
      if (a.lesson) { if (a.lesson !== 'resume') this.lessonAt = 0; this.play(); handled = true; }
      if (a.source) { this.source(a.source); handled = true; }
      if (a.oral) { this.startOral(); handled = true; }
      if (a.viva) { this.startViva(); handled = true; }
      if (a.scope === 'break') { this.startFix(); handled = true; }
      else if (a.scope === 'open') { this.go('scope'); handled = true; }
      else if (a.scope) { this.withScope((s) => s.measure(a.scope)).catch((e) => notify(e.message)); handled = true; }
      if (a.turn) await this.withScope(async (s) => { const me = (s.playing = {}); await s.reach(a.at); await s.turnTo(a.turn); if (s.playing === me) s.playing = null; s.changed(a.at); }).catch((e) => notify(e.message));
      if (a.glow) await this.withScope((s) => s.reach(a.glow)).catch((e) => notify(e.message));
      if (a.guess) { this.startGuess(); handled = true; }
      if (a.fault) { this.startFault(); handled = true; }
      if (a.net) { if (this.hasGame) this.startGame(); else notify('The waveform game needs PyTorch on this computer.'); handled = true; }
    }
    return handled;
  }

  // ---- part card and math

  card(part) {
    this.closeCard();
    const info = this.lab.parts[part], p = this.lab.params.find((q) => q.part === part);
    if (!info) return;
    this.paper.point(part);
    const box = this.partBox = el(`<div class="partcard" role="dialog" aria-label="${esc(info.name)}"><h3>${esc(info.name)}</h3><p>${esc(info.is)}</p>${p ? this.slider(p) : ''}<button type="button">Ask about it</button></div>`);
    const d = this.paper.draw.parts[part], s = this.paper.s, x = this.paper.ox + (d.at[0] + d.size[0] / 2 + 14) * s, y = this.paper.oy + d.at[1] * s;
    box.style.left = `${Math.min(x, this.stage.clientWidth - 270)}px`;
    box.style.top = `${Math.max(8, Math.min(y - 60, this.stage.clientHeight - 190))}px`;
    box.querySelector(':scope > button').onclick = () => { this.closeCard(); this.tutor.ask(`What does ${info.name} do here?`); };
    this.wireSliders(box);
    this.stage.append(box);
    this.away = (e) => { if (!box.contains(e.target) && !e.target.closest?.('[data-part][role]')) this.closeCard(); };
    this.esc = (e) => { if (e.key === 'Escape') this.closeCard(); };
    addEventListener('keydown', this.esc);
    setTimeout(() => { if (this.partBox === box) addEventListener('pointerdown', this.away); });
    box.querySelector('input, button').focus();
  }

  closeCard() {
    if (!this.partBox) return;
    this.partBox.remove(); this.partBox = null;
    removeEventListener('pointerdown', this.away); removeEventListener('keydown', this.esc);
  }

  openMath() {
    if (this.mathBox) { this.closeMath(); return; }
    this.mathBox = el(`<aside class="math" aria-label="The math"><header><h2>The math</h2><button type="button" class="icon" aria-label="Close the math">${ICON.close}</button></header><div></div></aside>`);
    this.mathBox.querySelector('button').onclick = () => this.closeMath();
    this.fillMath();
    document.body.append(this.mathBox);
    requestAnimationFrame(() => this.mathBox?.classList.add('open'));
  }

  fillMath() {
    this.mathBox.querySelector('div').innerHTML = math(this.key, this.values, this.sim.facts).map((b) => `<section><h3>${b.title}</h3>${b.lines.join('')}${b.formula ? `<p class="versus"><span>By hand <b>${b.formula}</b></span><span>ngspice <b>${b.sim}</b></span></p>` : ''}${b.note ? `<p>${b.note}</p>` : ''}</section>`).join('');
  }

  closeMath() {
    const m = this.mathBox;
    if (!m) return;
    this.mathBox = null;
    m.classList.remove('open');
    setTimeout(() => m.remove(), 260);
  }
}

// Which choice did the student mean? -1 if it is not clearly one of them.
export function closest(text, choices) {
  const plain = (s) => s.toLowerCase().replace(/five/g, '5').replace(/zero/g, '0').replace(/volts?/g, 'v').replace(/(\d) ?v\b/g, '$1 v').replace(/[^a-z0-9 ]/g, ' ').split(/\s+/)
    .map((w) => ({ smaller: 'shrinks', shrink: 'shrinks', less: 'shrinks', bigger: 'grows', larger: 'grows', grow: 'grows', same: 'nothing', change: 'changes', fall: 'falls', down: 'falls', drops: 'falls', rise: 'rises', up: 'rises', under: 'below', less_than: 'below', stays: 'stays', stay: 'stays' }[w] || w));
  const dull = new Set(['it', 'a', 'the', 'is', 'to', 'i', 'think', 'v', 'gets', 'will', 'little', 'put']);
  const said = plain(text).filter((w) => w && !dull.has(w));
  if (!said.length || said.length > 9 || /\b(why|how|what)\b/i.test(text)) return -1;
  const score = choices.map((c) => { const own = plain(c).filter((w) => w && !dull.has(w)); return own.filter((w) => said.includes(w)).length / own.length; });
  const best = Math.max(...score);
  return best >= 0.5 && score.filter((q) => q === best).length === 1 ? score.indexOf(best) : -1;
}


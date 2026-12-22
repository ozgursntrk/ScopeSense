// The paper: one circuit, and a chart recorder wired to it. The pens sit at the right edge,
// so time runs left to right like on a scope. Everything that moves on screen moves from here.

import { DRAWINGS } from './circuits.js';
import { drawing } from './drawings.js';
import { calm, clamp } from './net.js';

const INK = '#16242b', SOFT = '#73857f', GRID = '#d3dfcf', GRID2 = '#bccdb8';
const HOT = [222, 62, 34], COLD = [38, 84, 214], ZERO = [70, 88, 92];
const BINS = 512; // two cycles of a drawn guess
const SPEED = 132; // pixels of paper per second
const NS = 'http://www.w3.org/2000/svg';

export function voltColor(t, a = 1) {
  const to = t >= 0 ? HOT : COLD, k = Math.min(1, Math.abs(t)) ** 0.7;
  return `rgba(${ZERO.map((z, i) => Math.round(z + (to[i] - z) * k)).join()},${a})`;
}

function along(path) {
  const seg = [];
  let total = 0;
  for (let i = 1; i < path.length; i++) {
    const l = Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]);
    seg.push([total, l, path[i - 1], path[i]]);
    total += l;
  }
  return { total, at(d) {
    d = ((d % total) + total) % total;
    const s = seg.find((q) => d <= q[0] + q[1]) || seg.at(-1), k = (d - s[0]) / s[1];
    return [s[2][0] + (s[3][0] - s[2][0]) * k, s[2][1] + (s[3][1] - s[2][1]) * k];
  } };
}

export class Paper {
  constructor(host, lab, { onPart, onHold, only = false } = {}) { // `only`: the circuit fills the sheet, no recorder
    this.only = only;
    this.host = host; this.lab = lab; this.draw = DRAWINGS[lab.key] || drawing(lab);
    this.onPart = onPart; this.onHold = onHold;
    this.values = Object.fromEntries(lab.params.map((p) => [p.id, p.nominal]));
    this.sim = lab.sim; this.old = null;
    this.draw.fit?.(this.sim, this.values);
    this.phase = 0; this.t = 0; this.back = 0; this.held = false; this.holdAt = null;
    this.history = []; this.mode = 'generator'; this.hand = 0; this.want = 0; this.y = 0;
    this.built = 1; this.mix = 1; this.state = null; this.travel = this.draw.loops.map(() => 0);
    this.loops = this.draw.loops.map((l) => along(l.path));
    this.host.classList.add('paper');
    this.host.innerHTML = '<svg class="marker" aria-hidden="true"></svg><canvas aria-hidden="true"></canvas><svg class="parts"></svg>';
    [this.back1, this.canvas, this.front] = this.host.children;
    this.ctx = this.canvas.getContext('2d');
    this.drawParts();
    this.seen = new ResizeObserver(() => this.size());
    this.seen.observe(host);
    this.size();
    for (let i = 0; i < 700 && this.sim; i++) this.step(1 / 100); // start with a full sheet
    this.last = performance.now();
    if (calm()) this.hold();
    this.tick = this.tick.bind(this);
    this.raf = requestAnimationFrame(this.tick);
    this.drag();
  }

  static picture(host, lab) { // one still drawing of a circuit
    const p = new Paper(host, lab, { only: true });
    p.setMode('desk'); p.paint(); p.destroy();
  }

  destroy() { cancelAnimationFrame(this.raf); this.seen.disconnect(); this.dead = true; }

  // ---- drawing setup

  drawParts() {
    const [w, h] = this.draw.view;
    this.back1.setAttribute('viewBox', `0 0 ${w} ${h}`);
    this.front.setAttribute('viewBox', `0 0 ${w} ${h}`);
    let html = '';
    for (const [id, p] of Object.entries(this.draw.parts)) {
      const info = this.lab.parts[id];
      html += `<g class="part" data-part="${id}" ${info ? `role="button" tabindex="0" aria-label="${info.name}"` : ''}>`;
      if (info) html += `<rect class="hit" x="${p.at[0] - p.size[0] / 2}" y="${p.at[1] - p.size[1] / 2}" width="${p.size[0]}" height="${p.size[1]}" rx="10"/>`;
      html += `<g class="ink">${p.d}</g>`;
      if (p.text) html += `<text x="${p.text[0]}" y="${p.text[1]}" text-anchor="${p.text[2]}"></text>`;
      html += '</g>';
    }
    if (this.draw.svg) html = `<g class="imported">${this.draw.svg.replace(/^[^<]*/, '')}</g>`;
    if (this.draw.fill) html = `<rect class="charge" x="${this.draw.fill.x}" width="${this.draw.fill.w}" y="220" height="0"/>` + html;
    this.front.innerHTML = html;
    this.charge = this.front.querySelector('.charge');
    this.gates = Object.fromEntries([...this.front.querySelectorAll('.gate')].map((g) => [g.closest('.part').dataset.part, g]));
    this.front.addEventListener('click', (e) => this.pick(e));
    this.front.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); this.pick(e); }
    });
    this.relabel();
  }

  pick(e) {
    const g = e.target.closest('[data-part][role]');
    if (g) this.onPart?.(g.dataset.part, g);
  }

  relabel() {
    for (const [id, p] of Object.entries(this.draw.parts)) {
      if (p.text) this.front.querySelector(`[data-part="${id}"] text`).textContent = p.label(this.values) || '';
    }
  }

  size() {
    const W = this.host.clientWidth, H = this.host.clientHeight, [vw, vh] = this.draw.view;
    if (!W || !H) return;
    this.narrow = W < 720 && !this.only;
    const room = this.only ? [W - 12, H - 12] : this.narrow ? [W - 32, H * 0.5 - 10] : [Math.min(W * (this.mode === 'scope' || this.mode === 'desk' ? 0.37 : 0.43), 760), H];
    this.s = Math.min(room[0] / vw, room[1] / vh);
    this.ox = this.narrow || this.only ? (W - vw * this.s) / 2 : clamp((W - 1240) / 2, 18, this.mode === 'scope' || this.mode === 'desk' ? 30 : 70);
    this.oy = this.narrow ? 8 : (H - vh * this.s) / 2;
    for (const svg of [this.back1, this.front]) {
      Object.assign(svg.style, { left: `${this.ox}px`, top: `${this.oy}px`, width: `${vw * this.s}px`, height: `${vh * this.s}px` });
    }
    this.x0 = this.narrow ? 0 : this.ox + vw * this.s + 8;
    this.x1 = W - (this.narrow ? 54 : 84);
    this.top = this.narrow ? H * 0.57 : 52;
    this.bottom = H - 58;
    const d = Math.min(2, devicePixelRatio || 1);
    this.canvas.width = W * d; this.canvas.height = H * d;
    this.ctx.setTransform(d, 0, 0, d, 0, 0);
    this.W = W; this.H = H;
    this.host.parentElement.style.setProperty('--x0', `${this.x0}px`);
  }

  // Your hand gets a scale of its own if its volts are small on this paper, like a second scope channel.
  get handScale() {
    const [lo, hi] = this.limits, [a, b] = this.handRange;
    return (b - a) / (hi - lo) > 0.6 ? null : [a, b];
  }

  get handRange() {
    if (this.lab.key === 'bjt-bias') return [0, 3.4];
    if (this.draw.general) return this.transfer ? [this.transfer.from, this.transfer.to] : [-1, 1];
    const most = this.draw.hand(this.values);
    return [-most, most];
  }

  Yin(v) {
    const own = this.mode === 'hand' && this.handScale;
    if (!own) return this.Y(v);
    const room = (this.bottom - this.top) * 0.88;
    return (this.top + this.bottom) / 2 + room / 2 - ((v - own[0]) / (own[1] - own[0])) * room;
  }

  Y(v) {
    const [lo, hi] = this.limits;
    return this.bottom - ((v - lo) / (hi - lo)) * (this.bottom - this.top);
  }

  // ---- what the circuit is doing

  get limits() {
    const [a, b] = this.draw.range(this.values), c = this._lim || [a, b];
    this._lim = [c[0] + (a - c[0]) * 0.12, c[1] + (b - c[1]) * 0.12];
    return this._lim;
  }

  get cycle() { // seconds on screen for one real period
    if (this.lab.key === 'rc-lowpass') return 1.8 * (1000 / this.values.f) ** 0.45;
    if (this.draw.general) return this.sim.twice ? 2.4 : 1.9;
    return { 'opamp-integrator': 2.2 * (500 / this.values.f) ** 0.45, 'bridge-reservoir': 2.4 }[this.lab.key] || 1.9;
  }

  get slowed() { return this.mode === 'generator' || this.mode === 'scope' || this.mode === 'desk' ? this.cycle / this.sim.period : this.draw.slow || 1000; }

  sample(sim, phase) {
    const n = sim.in.length, x = phase * n, i = Math.floor(x) % n, j = (i + 1) % n, k = x - Math.floor(x);
    const mix = (a) => a[i] + (a[j] - a[i]) * k;
    const s = { in: mix(sim.in), out: mix(sim.out), i: mix(sim.i), e: sim.emitter ?? 0 };
    if (sim.nodes) { s.n = {}; const m = Object.values(sim.nodes)[0].length, q = Math.floor(phase * m) % m; for (const n in sim.nodes) s.n[n] = sim.nodes[n][q]; }
    return s;
  }

  live(vin, dt) { // your hand is the input: solve the same circuit in real time
    const v = this.values;
    if (this.lab.key === 'rc-lowpass') {
      const tau = v.r * 1e-7 * this.draw.slow;
      this.y += (vin - this.y) * (1 - Math.exp(-dt / tau));
      return { in: vin, out: this.y, i: ((vin - this.y) / v.r) * 1000, e: 0 };
    }
    if (this.lab.key === 'diode-halfwave') {
      const out = look(this.curve, vin);
      return { in: vin, out, i: (out / v.r) * 1000, e: 0 };
    }
    if (this.lab.key === 'bridge-reservoir') {
      const top = Math.abs(vin) - (this.sim.facts?.two_diode_drops ?? 1.3), was = this.y, load = (was / v.rl) * 1000;
      if (top > was) this.y += (top - was) * (1 - Math.exp(-dt / 0.03));
      else this.y *= Math.exp(-dt / (v.rl * v.c * 100));
      return { in: vin, out: this.y, i: top > was ? load + ((this.y - was) / dt) * v.c * 1e5 : 0, e: 0 };
    }
    if (this.lab.key === 'opamp-integrator') {
      this.y += ((-vin * v.rf) / 1000 - this.y) * (1 - Math.exp(-dt / (v.rf * 1e-4)));
      this.y = clamp(this.y, -12, 12);
      return { in: vin, out: this.y, i: vin, e: 0 };
    }
    const t = this.transfer;
    if (!t) return { in: vin, out: this.draw.general ? 0 : 10, i: 0, e: 0 };
    const x = clamp(((vin - t.from) / (t.to - t.from)) * (t.out.length - 1), 0, t.out.length - 1.001);
    const k = Math.floor(x), f = x - k, m = (a) => a[k] + (a[k + 1] - a[k]) * f, out = m(t.out);
    if (t.nodes) return { in: vin, out, i: 0, e: 0, n: Object.fromEntries(Object.entries(t.nodes).map(([n, a]) => [n, m(a)])) };
    return { in: vin, out, i: ((10 - out) / v.rc) * 1000, e: m(t.e) };
  }

  step(dt) {
    if (!this.sim) return;
    this.t += dt;
    let s;
    if (this.mode === 'generator' || this.mode === 'desk' || (this.mode === 'scope' && this.lab.key !== 'bjt-bias')) {
      this.phase = (this.phase + dt / this.cycle) % 1;
      s = this.sample(this.sim, this.phase);
      if (this.mix < 1) { // settle into the new circuit instead of jumping
        this.mix = Math.min(1, this.mix + dt / 0.45);
        const a = this.sample(this.was, this.phase), k = this.mix * this.mix * (3 - 2 * this.mix);
        for (const q of ['in', 'out', 'i', 'e']) s[q] = a[q] + (s[q] - a[q]) * k;
      }
      if (this.old) s.old = this.sample(this.old, this.phase).out;
    } else if (this.mode === 'hand') {
      this.hand += (this.want - this.hand) * (1 - Math.exp(-dt / 0.05));
      s = this.live(this.hand, dt);
    } else if (this.mode === 'wiggle' || this.mode === 'scope') {
      this.hand = this.sim.in[0] + (this.mode === 'scope' ? 0.2 : 0.3) * Math.sin((2 * Math.PI * this.t) / 1.9);
      s = this.live(this.hand, dt);
    } else if (this.mode === 'mystery') {
      this.phase = (this.phase + dt / this.cycle) % 1;
      const m = this.probing;
      s = { in: undefined, out: undefined, i: 0, e: 0 };
      if (m) { const q = this.sample({ in: m.healthy, out: m.wave, i: m.wave }, this.phase); s.in = q.in / m.gain; s.out = q.out / m.gain; }
    } else return;
    s.t = this.t;
    this.push(s, dt);
  }

  push(s, dt = 1 / 60) {
    this.history.push(s);
    if (this.history.length > 6000) this.history.splice(0, 2000);
    this.draw.loops.forEach((l, k) => { this.travel[k] += clamp(l.flow(s, this.values), -1.6, 1.6) * 88 * dt; });
  }

  sound(points, dt) { // audio frames arrive as [in, out] pairs
    points.forEach(([a, b], k) => {
      this.t += dt / points.length;
      this.push({ in: a, out: b, i: 0, e: 0, t: this.t }, dt / points.length);
    });
  }

  swing(seconds = 1.6) { // how much of the input got through lately
    let a = [9e9, -9e9], b = [9e9, -9e9];
    for (let k = this.history.length - 1; k >= 0 && this.t - this.history[k].t < seconds; k--) {
      const h = this.history[k];
      a = [Math.min(a[0], h.in), Math.max(a[1], h.in)];
      b = [Math.min(b[0], h.out), Math.max(b[1], h.out)];
    }
    return { in: a[1] - a[0], out: b[1] - b[0], low: b[0] };
  }

  // ---- controls

  show(sim, values, { keepOld = false } = {}) {
    if (keepOld) this.old = this.sim;
    this.was = this.sim; this.mix = 0;
    this.sim = sim; this.values = { ...values };
    this.rescale();
    this.recurve(); this.relabel();
  }

  recurve() {
    if (this.lab.key !== 'diode-halfwave') return;
    const pairs = this.sim.in.map((v, k) => [v, this.sim.out[k]]).sort((p, q) => p[0] - q[0]);
    this.curve = pairs;
  }

  // While the old trace is there to compare, both share one scale. A small output then looks small.
  rescale() { if (this.sim) this.draw.fit?.(this.old ? { ...this.sim, out: [...this.sim.out, ...this.old.out] } : this.sim, this.values); }

  forget() { if (!this.old) return; this.old = null; this.rescale(); }

  // ---- playing: a broken circuit that only shows what you measured, and a sheet to draw on

  probe(m) { // m = { probe, wave, healthy, unit }
    const most = Math.max(...m.wave.map(Math.abs), ...m.healthy.map(Math.abs)), room = Math.max(...this.draw.range(this.values)) * 0.92;
    this.probing = { ...m, gain: [1, 2, 5, 10].find((g) => most / g <= room) || 20 };
    this.known = { ...this.known, [m.probe]: true };
    this.history = [];
  }

  startMystery() { this.setMode('mystery'); this.probing = null; this.known = {}; this.history = []; }

  startGuess(input, before = null) { // `before` is the output you already know, dashed
    this.setMode('guess');
    if (before) this.draw.fit?.({ ...this.sim, out: [...this.sim.out, ...before] }, this.values);
    const [lo, hi] = this.draw.range(this.values), low = Math.min(...input), high = Math.max(...input), small = this.draw.general && high - low < 0.25 * (hi - lo);
    this.guess = { input, before, small, pen: new Float32Array(BINS).fill(NaN), truth: null, at: 0,
      y: small ? (v) => (this.top + this.bottom) / 2 - ((v - (low + high) / 2) / (high - low || 1)) * 0.3 * (this.bottom - this.top) : (v) => this.Y(v) };
  }

  penned() { // both cycles folded into one, gaps filled in
    const n = 256, got = Array.from({ length: n }, (_, k) => {
      const v = [this.guess.pen[k], this.guess.pen[k + n]].filter((q) => !Number.isNaN(q));
      return v.length ? v.reduce((a, b) => a + b) / v.length : NaN;
    });
    const seen = got.flatMap((v, k) => (Number.isNaN(v) ? [] : [k]));
    if (seen.length < n * 0.7) return null;
    return got.map((v, k) => {
      if (!Number.isNaN(v)) return v;
      const after = seen.find((q) => q > k) ?? seen[0] + n, before = seen.findLast((q) => q < k) ?? seen.at(-1) - n;
      const f = (k - before) / (after - before);
      return got[(before + n) % n] * (1 - f) + got[after % n] * f;
    });
  }

  reveal(truth) { this.guess.truth = truth; this.guess.at = performance.now(); }

  stroke(x, y, from) {
    const k = clamp(Math.floor(((x - this.x0) / (this.x1 - this.x0)) * BINS), 0, BINS - 1);
    const [lo, hi] = this.limits, v = lo + ((this.bottom - clamp(y, this.top, this.bottom)) / (this.bottom - this.top)) * (hi - lo);
    const a = from || { k, v }, step = Math.sign(k - a.k) || 1;
    for (let q = a.k; q !== k + step; q += step) this.guess.pen[q] = k === a.k ? v : a.v + ((v - a.v) * (q - a.k)) / (k - a.k);
    return { k, v };
  }

  setMode(mode) {
    if (mode === this.mode) return;
    const was = this.mode;
    this.mode = mode; this.forget(); this.release();
    if ([was, mode].some((m) => m === 'scope' || m === 'desk')) this.size();
    if (mode === 'hand') {
      const [a, b] = this.handRange;
      this.want = this.hand = this.lab.key === 'bjt-bias' ? this.sim.in[0] : (a + b) / 2;
      this.y = 0; this.recurve(); this.history = [];
    }
  }

  setHand(f) { // -1 (bottom) to 1 (top)
    const [a, b] = this.handRange;
    this.want = a + ((clamp(f, -1, 1) + 1) / 2) * (b - a);
  }

  hold(at = 'here') {
    if (this.lab.key === 'bjt-bias' && at !== 'here') at = 'here';
    if (at === 'here' || this.mode !== 'generator') { this.held = true; this.holdAt = null; this.onHold?.(true); }
    else { this.held = false; this.back = 0; this.holdAt = this.peakPhase(at); }
  }

  peakPhase(at) {
    const a = this.sim.in, want = at === 'up' ? Math.max(...a) : Math.min(...a);
    const there = a.flatMap((v, k) => (Math.abs(v - want) < 1e-3 * Math.abs(want) ? [k] : []));
    return (there[there.length >> 1] / a.length - (this.draw.early || 0) + 1) % 1;
  }

  release() { this.held = false; this.back = 0; this.holdAt = null; this.onHold?.(false); }

  drag() {
    let from = null;
    const c = this.host;
    let pen = null;
    const here = (e) => { const r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    c.addEventListener('pointerdown', (e) => {
      if (this.mode === 'guess' && !this.guess.truth) {
        const [x, y] = here(e);
        if (x < this.x0 - 12 || y < this.top - 24) return;
        c.setPointerCapture(e.pointerId);
        pen = this.stroke(x, y);
        return;
      }
      if (this.mode !== 'generator' || e.target.closest('.part[role]')) return;
      const r = c.getBoundingClientRect();
      if (this.narrow ? e.clientY - r.top < this.top - 30 : e.clientX - r.left < this.x0 - 10) return;
      from = { x: e.clientX, back: this.back };
      c.setPointerCapture(e.pointerId);
      this.hold();
    });
    c.addEventListener('pointermove', (e) => {
      if (pen) { pen = this.stroke(...here(e), pen); return; }
      if (from) this.back = clamp(from.back + (e.clientX - from.x) / SPEED, 0, 5);
      else if (this.mode === 'hand' && !this.camera) {
        const r = c.getBoundingClientRect(), y = e.clientY - r.top;
        const mid = (this.top + this.bottom) / 2, half = (this.bottom - this.top) / 2;
        this.setHand((mid - y) / half);
      }
    });
    const stop = () => { from = null; if (pen) { pen = null; this.onPen?.(this.penned()); } };
    c.addEventListener('pointerup', stop);
    c.addEventListener('pointercancel', stop);
  }

  nudge(seconds) { this.hold(); this.back = clamp(this.back + seconds, 0, 5); }

  async build() { // draw the circuit as if by hand
    if (calm()) { this.built = 1; return; }
    this.history = []; this.phase = 0; this.built = 0;
    this.front.classList.add('building');
    const parts = [...this.front.querySelectorAll('.part')];
    parts.forEach((g, k) => {
      g.style.setProperty('--d', `${250 + k * 380}ms`);
      g.querySelectorAll('.ink > *').forEach((n) => n.setAttribute('pathLength', 1));
    });
    this.buildFor = 350 + parts.length * 380;
    this.buildAt = performance.now();
  }

  point(part, note = '') { // the highlighter
    this.back1.innerHTML = '';
    this.front.querySelector('.scribble')?.remove();
    if (!part) return;
    const p = this.draw.parts[part], n = this.draw.nodes[part];
    if (!p && !n) return;
    const [x, y] = p ? p.at : n, [w, h] = p ? p.size : [56, 56];
    const tall = h > w * 1.3;
    const long = (tall ? h : w) + 22, thick = (tall ? w : h) * 0.72;
    const g = document.createElementNS(NS, 'g');
    const a = long / 2;
    g.setAttribute('transform', `translate(${x} ${y}) rotate(${tall ? 87 : -3})`);
    g.innerHTML = `<path class="mark" pathLength="1" stroke-width="${thick}" d="M${-a} ${thick * 0.06}C${-a / 3} ${-thick * 0.1} ${a / 3} ${thick * 0.12} ${a} ${-thick * 0.04}"/>`;
    this.back1.append(g);
    if (note) {
      const t = document.createElementNS(NS, 'text');
      const [nx, ny, anchor] = p?.note || this.draw.notes?.[part] || [x, y + h / 2 + 22, 'middle'];
      t.setAttribute('class', 'scribble');
      t.setAttribute('x', nx); t.setAttribute('y', ny);
      t.setAttribute('text-anchor', anchor);
      t.textContent = note;
      this.front.append(t);
    }
  }

  // ---- one frame

  tick(now) {
    if (this.dead) return;
    const dt = Math.min(this.mode === 'hand' ? 0.2 : 0.05, (now - this.last) / 1000);
    this.last = now;
    if (this.built < 1) {
      this.built = clamp((now - this.buildAt) / this.buildFor, 0, 1);
      if (this.built === 1) this.front.classList.remove('building');
    } else if (!this.held && !document.hidden) {
      const n = this.mode === 'generator' ? 3 : Math.ceil(dt / 0.02) || 1;
      for (let k = 0; k < n && !this.held; k++) {
        const before = this.phase;
        this.step(dt / n);
        if (this.holdAt != null) {
          const a = (this.holdAt - before + 1) % 1, b = (this.phase - before + 1) % 1;
          if (a <= b) { this.held = true; this.holdAt = null; this.onHold?.(true); }
        }
      }
    }
    this.paint();
    this.raf = requestAnimationFrame(this.tick);
  }

  current() {
    const h = this.history;
    if (!h.length) return { in: 0, out: 0, i: 0, e: 0, t: this.t };
    if (!this.back) return h.at(-1);
    const t = this.t - this.back;
    let lo = 0, hi = h.length - 1;
    while (lo < hi) { const m = (lo + hi) >> 1; if (h[m].t < t) lo = m + 1; else hi = m; }
    return h[lo];
  }

  paintChart(c, { now, still, gain, top }) { // the recorder: paper, pens' traces and scale
    const { x0, x1, H } = this, [lo, hi] = this.limits;

    // moving grid
    const gy = (this.bottom - this.top) / 8, shift = (now * SPEED) % (gy * 5);
    for (let k = -5; x1 - shift - k * gy > x0; k++) {
      const x = x1 - shift - k * gy;
      if (x > x1) continue;
      c.strokeStyle = ((k % 5) + 5) % 5 ? GRID : GRID2; c.lineWidth = 1;
      c.beginPath(); c.moveTo(x, this.top); c.lineTo(x, this.bottom); c.stroke();
    }
    for (let k = 0; k <= 8; k++) {
      c.strokeStyle = GRID; c.beginPath(); c.moveTo(x0, this.top + k * gy); c.lineTo(x1, this.top + k * gy); c.stroke();
    }
    c.strokeStyle = SOFT; c.lineWidth = 1; c.beginPath(); c.moveTo(x0, this.Y(0)); c.lineTo(x1, this.Y(0)); c.stroke();
    c.font = '500 14px Bricolage, sans-serif'; c.fillStyle = SOFT; c.textAlign = 'left'; c.textBaseline = 'middle';
    for (const v of this.draw.ticks || [-this.values.a, 0, this.values.a]) c.fillText(`${v > 0 && lo < -0.7 ? '+' : v < 0 ? '−' : ''}${+Math.abs(v * gain).toPrecision(3)}${this.narrow ? '' : ` ${(this.mode === 'mystery' && this.probing?.unit) || 'V'}`}`, x1 + 18, this.Y(v));

    // traces, newest at the pens
    const h = this.history;
    const trace = (get, Y = (v) => this.Y(v)) => {
      c.beginPath();
      let on = false;
      for (let k = h.length - 1; k >= 0; k--) {
        if (h[k].t > now + 1e-6) continue;
        const v = get(h[k]), x = x1 - (now - h[k].t) * SPEED;
        if (v === undefined) on = false;
        else { if (on) c.lineTo(x, Y(v)); else c.moveTo(x, Y(v)); on = true; }
        if (x < x0) break;
      }
    };
    if (still) this.paintGuess(c);
    c.save();
    c.beginPath(); c.rect(x0, this.top - 8, still ? 0 : x1 - x0 + 6, this.bottom - this.top + 16); c.clip(); // old paper may have another scale
    c.lineJoin = 'round'; c.lineCap = 'round';
    const wash = c.createLinearGradient(0, this.Y(top), 0, this.Y(-top));
    for (const k of [1, 0.5, 0.15, 0, -0.15, -0.5, -1]) wash.addColorStop((1 - k) / 2, voltColor(k));
    trace((q) => q.old); c.strokeStyle = voltColor(0, 0.5); c.lineWidth = 2; c.setLineDash([3, 7]); c.stroke(); c.setLineDash([]);
    trace((q) => q.in, (v) => this.Yin(v)); c.strokeStyle = SOFT; c.lineWidth = 1.75; c.stroke();
    trace((q) => q.out); c.strokeStyle = wash; c.lineWidth = 4.5; c.stroke();
    c.restore();
    if (!this.narrow && !still) { // the old end of the paper fades away
      const fade = c.createLinearGradient(x0, 0, x0 + 70, 0);
      fade.addColorStop(0, '#f6f9f3'); fade.addColorStop(1, 'rgba(246,249,243,0)');
      c.fillStyle = fade; c.fillRect(x0 - 1, this.top - 8, 72, this.bottom - this.top + 16);
    }
  }

  paint() {
    const c = this.ctx, { W, H, x1 } = this, [lo, hi] = this.limits, still = this.mode === 'guess', now = still ? 0 : this.t - this.back;
    const dark = still ? !this.guess.truth : this.mode === 'mystery', gain = (this.mode === 'mystery' && this.probing?.gain) || 1;
    const s = (this.state = this.current()), top = Math.max(Math.abs(lo), Math.abs(hi)) / 1.2;
    c.clearRect(0, 0, W, H);

    const bare = this.mode === 'scope' || this.mode === 'desk', hot = this.draw.general ? this.draw.top : top;
    if (!bare) this.paintChart(c, { now, still, gain, top });
    c.lineJoin = 'round'; c.lineCap = 'round';

    // wires, colored by their voltage right now
    const P = ([x, y]) => [this.ox + x * this.s, this.oy + y * this.s];
    const volts = dark ? {} : this.draw.volts(still ? { in: 0, out: 0, i: 0, e: 0 } : s), grow = this.built;
    if (dark && s.out !== undefined && this.probing && ['in', 'out', 'e'].includes(this.probing.probe)) volts[this.probing.probe] = s.out * gain;
    const wire = (pts, style, width, part = 1) => {
      c.beginPath(); pts.forEach((p, k) => (k ? c.lineTo(...P(p)) : c.moveTo(...P(p))));
      if (part < 1) { const l = along(pts).total * this.s; c.setLineDash([l * part, l + 9]); }
      c.strokeStyle = style; c.lineWidth = width; c.stroke(); c.setLineDash([]);
    };
    const names = Object.keys(this.draw.nets);
    names.forEach((n, k) => {
      const part = clamp(grow * names.length * 1.15 - k, 0, 1);
      if (part) for (const pts of this.draw.nets[n]) wire(pts, voltColor((volts[n] || 0) / hot), 3.5, part);
    });
    if (grow < 1) return;

    if (this.mode === 'mystery' || still) {
      if (s.out !== undefined && !still) { c.fillStyle = voltColor(s.out / top); c.beginPath(); c.arc(x1, this.Y(s.out), 7.5, 0, 7); c.fill(); }
      for (const g of Object.values(this.gates)) { if (this.lab.key !== 'bjt-bias') g.style.fill = 'none'; else g.style.stroke = INK; }
      if (this.charge) this.charge.setAttribute('height', 0);
      return;
    }

    // charge moving through the parts
    if (this.sim) this.draw.loops.forEach((l, k) => {
      const path = this.loops[k];
      c.fillStyle = INK;
      for (let q = 0; q < l.n; q++) {
        const [x, y] = P(path.at(this.travel[k] - this.back * l.flow(s, this.values) * 88 + (q * path.total) / l.n));
        c.beginPath(); c.arc(x, y, l.small ? 2 : 3.1, 0, 7); c.fill();
      }
    });

    // probe leads run around the paper to the pens
    const lead = (name, v, color, width, r) => {
      const { from, side } = this.draw.leads[name], y = name === 'in' ? this.Yin(v) : this.Y(v), a = P(from), up = side === 'top' || this.narrow;
      const rail = this.narrow ? this.top - (name === 'in' ? 12 : 24) : up ? (name === 'in' ? 13 : 27) : H - 11;
      const d = up ? 1 : -1, q = 14, end = x1 + (name === 'in' ? 9 : 0);
      c.strokeStyle = color; c.lineWidth = width; c.beginPath(); c.moveTo(...a);
      const first = this.narrow ? rail - q : rail + d * q, by = this.draw.leads[name].by;
      if (by) { const bx = P([by, 0])[0]; c.lineTo(bx - q, a[1]); c.quadraticCurveTo(bx, a[1], bx, a[1] + (first < a[1] ? -q : q)); a[0] = bx; }
      c.lineTo(a[0], first); c.quadraticCurveTo(a[0], rail, a[0] + q, rail);
      c.lineTo(end - q, rail); c.quadraticCurveTo(end, rail, end, rail + d * q);
      c.lineTo(end, y - d * (end === x1 ? 0 : 12));
      if (end !== x1) c.quadraticCurveTo(end, y, x1, y);
      c.stroke();
      c.fillStyle = color; c.beginPath(); c.arc(...P(from), width + 2.5, 0, 7); c.fill();
      c.beginPath(); c.arc(x1, y, r, 0, 7); c.fill();
      if (name === 'in') { c.beginPath(); c.arc(x1, y, r - 2.5, 0, 7); c.fillStyle = '#f6f9f3'; c.fill(); }
      if (name === 'in' && this.mode === 'hand' && !this.narrow) {
        c.font = '600 15px Bricolage, sans-serif'; c.textAlign = 'right'; c.textBaseline = 'middle';
        const text = `Your hand ${v < -0.005 ? '−' : ''}${Math.abs(v).toFixed(Math.abs(v) < 10 ? 2 : 1)} V`, w = c.measureText(text).width, ty = y < this.top + 40 ? y + 26 : y - 26;
        c.fillStyle = '#f6f9f3e6'; c.fillRect(x1 - 26 - w, ty - 12, w + 12, 24); c.fillStyle = INK; c.fillText(text, x1 - 20, ty); c.textAlign = 'left';
      }
    };
    if (this.mode === 'scope') this.cables(c, P);
    else if (!bare && this.draw.leads.out) {
      if (this.draw.leads.in) lead('in', s.in, SOFT, 1.5, this.mode === 'hand' ? 12 : 5.5);
      lead('out', s.out, voltColor(s.out / top), 2.5, 7.5);
    }

    // parts that show their state
    if (this.charge) {
      const { y0, y1 } = this.draw.fill, f = clamp(Math.abs(s.out) / (this.draw.fill.top || 1), 0, 1) * (y0 - y1);
      this.charge.setAttribute('y', y0 - f); this.charge.setAttribute('height', f);
      this.charge.setAttribute('fill', voltColor(s.out / (this.draw.fill.top || 1), 0.85));
    }
    const lit = this.draw.gates?.(s) || {};
    for (const [id, g] of Object.entries(this.gates)) {
      const on = clamp(lit[id] || 0, 0, 1);
      if (/^[QM]/.test(id)) g.style.stroke = voltColor(on);
      else g.style.fill = `rgba(${HOT.join()},${on * 0.9})`;
    }
  }

  cables(c, P) { // the two probes, from the circuit into the scope
    if (!this.jacks || this.narrow) return;
    for (const name of ['in', 'out']) {
      const to = this.jacks[name];
      if (!to || !this.draw.leads[name]) continue;
      const { from, side, by } = this.draw.leads[name], a = P(from), start = P(from), up = side === 'top', rail = up ? (name === 'in' ? 13 : 27) : this.H - 11, d = up ? 1 : -1, q = 14, x = to[0] - (name === 'in' ? 14 : 24);
      c.beginPath(); c.moveTo(...a);
      if (by) { const bx = P([by, 0])[0]; c.lineTo(bx - q, a[1]); c.quadraticCurveTo(bx, a[1], bx, a[1] + (rail < a[1] ? -q : q)); a[0] = bx; }
      c.lineTo(a[0], rail + d * q); c.quadraticCurveTo(a[0], rail, a[0] + q, rail);
      c.lineTo(x - q, rail); c.quadraticCurveTo(x, rail, x, rail + d * q);
      c.lineTo(x, to[1] - d * q); c.quadraticCurveTo(x, to[1], Math.min(to[0], x + q), to[1]); c.lineTo(to[0] + 2, to[1]);
      c.strokeStyle = INK; c.lineWidth = 6; c.stroke();
      c.strokeStyle = this.jacks.colors[name]; c.lineWidth = 3; c.stroke();
      c.fillStyle = INK; c.beginPath(); c.arc(...start, 7, 0, 7); c.fill();
      c.fillStyle = this.jacks.colors[name]; c.beginPath(); c.arc(...start, 4.5, 0, 7); c.fill();
    }
  }

  paintGuess(c) { // two cycles, standing still
    const { x0, x1 } = this, g = this.guess, X = (k) => x0 + ((x1 - x0) * k) / BINS, [lo, hi] = this.limits, top = Math.max(-lo, hi) / 1.2;
    c.lineJoin = 'round'; c.lineCap = 'round';
    c.strokeStyle = SOFT; c.lineWidth = 1.75; c.beginPath();
    for (let k = 0; k < BINS; k++) c.lineTo(X(k), g.y(g.input[k % 256]));
    c.stroke();
    if (g.before) {
      c.strokeStyle = voltColor(0, 0.75); c.lineWidth = 2.5; c.setLineDash([10, 8]); c.beginPath();
      for (let k = 0; k < BINS; k++) c.lineTo(X(k), this.Y(g.before[k % 256]));
      c.stroke(); c.setLineDash([]);
    }
    if (g.small) { c.font = '500 14px Bricolage, sans-serif'; c.fillStyle = SOFT; c.textAlign = 'left'; c.fillText('Gray: the input, enlarged', x0 + 14, this.bottom + 24); }
    if (g.truth) {
      const upto = Math.min(1, (performance.now() - g.at) / 1300) * BINS, wash = c.createLinearGradient(0, this.Y(top), 0, this.Y(-top));
      for (const k of [1, 0.5, 0.15, 0, -0.15, -0.5, -1]) wash.addColorStop((1 - k) / 2, voltColor(k));
      c.strokeStyle = wash; c.lineWidth = 5; c.beginPath();
      for (let k = 0; k < upto; k++) c.lineTo(X(k), this.Y(g.truth[k % 256]));
      c.stroke();
    }
    c.strokeStyle = INK; c.lineWidth = g.truth ? 2 : 4; c.setLineDash(g.truth ? [2, 7] : []); c.beginPath();
    let on = false, any = false;
    for (let k = 0; k < BINS; k++) {
      if (Number.isNaN(g.pen[k])) { on = false; continue; }
      any = true;
      if (on) c.lineTo(X(k), this.Y(g.pen[k])); else c.moveTo(X(k), this.Y(g.pen[k]));
      on = true;
    }
    c.stroke(); c.setLineDash([]);
    if (!any) {
      c.font = '700 30px Shantell, cursive'; c.fillStyle = INK; c.textAlign = 'center';
      c.fillText('Draw the output here', (x0 + x1) / 2, this.top + 26); c.textAlign = 'left';
    }
  }
}

export function look(pairs, x) {
  if (!pairs) return 0;
  if (x <= pairs[0][0]) return pairs[0][1];
  if (x >= pairs.at(-1)[0]) return pairs.at(-1)[1];
  let lo = 0, hi = pairs.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (pairs[m][0] <= x) lo = m; else hi = m; }
  const [a, b] = [pairs[lo], pairs[hi]];
  return a[1] + ((b[1] - a[1]) * (x - a[0])) / (b[0] - a[0] || 1);
}

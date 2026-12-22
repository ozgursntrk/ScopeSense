// The practice oscilloscope. A real front panel, a real screen, and ngspice behind it.
// The tutor turns the same knobs as you do. Its hand is the yellow ring.

import { calm, call, clamp, el, notify, wait } from './net.js';

const steps = (from, to) => { const out = []; for (let e = -8; e < 3; e++) for (const m of [1, 2, 5]) { const v = +(m * 10 ** e).toPrecision(1); if (v >= from * 0.999 && v <= to) out.push(v); } return out; };
const VOLTS = steps(0.002, 10), TIMES = steps(1e-7, 0.05);
const INK = { 1: '#ffd84a', 2: '#5fd0ff' }, GLOW = { 1: 'rgba(255,216,74,.2)', 2: 'rgba(95,208,255,.2)' };
const unit = (v, u) => { const a = Math.abs(v), [k, p] = a >= 1 || a === 0 ? [1, ''] : a >= 0.9995e-3 ? [1e3, 'm'] : a >= 0.9995e-6 ? [1e6, 'µ'] : [1e9, 'n']; return `${+(v * k).toPrecision(3)} ${p}${u}`; };
const near = (list, v) => list.reduce((b, q, k) => (Math.abs(Math.log(q / v)) < Math.abs(Math.log(list[b] / v)) ? k : b), 0);
const fine = (x) => Math.round(x * 100) / 100;

// The same moves in the language that bench scopes speak (SCPI, Rigol DS1000Z programming guide).
const num = (v) => String(+v.toPrecision(4));
const COMMAND = {
  v1: (s) => `:CHANnel1:SCALe ${num(s.v1 * s.x1)}`, v2: (s) => `:CHANnel2:SCALe ${num(s.v2 * s.x2)}`,
  p1: (s) => `:CHANnel1:OFFSet ${num(s.p1 * s.v1 * s.x1)}`, p2: (s) => `:CHANnel2:OFFSet ${num(s.p2 * s.v2 * s.x2)}`,
  c1: (s) => `:CHANnel1:COUPling ${s.c1}`, c2: (s) => `:CHANnel2:COUPling ${s.c2}`,
  x1: (s) => `:CHANnel1:PROBe ${s.x1}`, x2: (s) => `:CHANnel2:PROBe ${s.x2}`,
  on1: (s) => `:CHANnel1:DISPlay ${s.on1 ? 'ON' : 'OFF'}`, on2: (s) => `:CHANnel2:DISPlay ${s.on2 ? 'ON' : 'OFF'}`,
  t: (s) => `:TIMebase:MAIN:SCALe ${num(s.t)}`,
  src: (s) => `:TRIGger:EDGe:SOURce CHANnel${s.src}`, slope: (s) => `:TRIGger:EDGe:SLOPe ${s.slope > 0 ? 'POSitive' : 'NEGative'}`,
  level: (s) => `:TRIGger:EDGe:LEVel ${num(s.level * s[`x${s.src}`])}`,
  cur: (s) => (s.cur === 'off' ? ':CURSor:MODE OFF' : `:CURSor:MANual:TYPE ${s.cur === 'time' ? 'X' : 'Y'}`),
};

export class Scope {
  constructor(view) {
    this.view = view; this.key = view.key; this.s = null; this.sweeps = []; this.lastSweep = 0; this.turns = {};
    this.node = el(`<div class="scope" role="group" aria-label="Practice oscilloscope">
      <canvas class="tube" tabindex="0" role="img" aria-label="Scope screen"></canvas>
      <div class="panel">
        ${[1, 2].map((n) => `<div class="unit ch${n}"><button type="button" class="ch" data-toggle="on${n}">CH${n}</button>
          ${this.knob(`v${n}`, `Volts per division, channel ${n}`, 'Volts/div')}${this.knob(`p${n}`, `Position, channel ${n}`, 'Position', true)}
          <div class="pair"><button type="button" data-toggle="c${n}" aria-label="Coupling, channel ${n}"></button><button type="button" data-toggle="x${n}" aria-label="Probe menu, channel ${n}"></button></div></div>`).join('')}
        <div class="unit"><b>Time</b>${this.knob('t', 'Time per division', 'Time/div')}${this.knob('h', 'Horizontal position', 'Position', true)}</div>
        <div class="unit"><b>Trigger</b>${this.knob('level', 'Trigger level', 'Level')}<div class="pair"><button type="button" data-toggle="src" aria-label="Trigger source"></button><button type="button" data-toggle="slope" aria-label="Trigger slope"></button></div></div>
        <div class="row"><button type="button" data-toggle="cur">Cursors</button><button type="button" data-toggle="meas">Measure</button><button type="button" data-auto>Auto</button></div>
      </div><i class="hand" hidden></i></div>`);
    this.tube = this.node.querySelector('.tube'); this.hand = this.node.querySelector('.hand');
    this.wire();
  }

  knob(at, name, label, small) {
    return `<label class="dial ${small ? 'small' : ''}"><span class="knob" role="slider" tabindex="0" data-at="${at}" aria-label="${name}" aria-valuenow="0"><i></i></span><small>${label}</small><output></output></label>`;
  }

  // ---- settings

  api(body) { return call(`tutor/${this.key}/scope`, { settings: this.view.settings(), ...body }); }

  async mount() {
    this.view.stage.append(this.node);
    const { waves, power_on: on, tidy, measures } = await this.api({});
    this.w = waves; this.good = tidy; this.measures = measures;
    this.s = this.view.scopeMemory || { ...on };
    this.node.classList.toggle('single', !waves['1']);
    this.seen = new ResizeObserver(() => this.place());
    this.seen.observe(this.node);
    this.label(); this.place();
    this.tick = this.tick.bind(this);
    this.raf = requestAnimationFrame(this.tick);
  }

  async refresh() { // a part of the circuit changed
    const { waves, tidy } = await this.api({});
    this.w = waves; this.good = tidy;
    this.changed();
  }

  destroy() {
    this.dead = true; this.playing = null; cancelAnimationFrame(this.raf); clearTimeout(this.soon); this.seen?.disconnect();
    if (this.s && !this.fix) this.view.scopeMemory = this.s;
    this.view.paper.jacks = null;
    this.node.remove();
  }

  put(patch) { // the one place where a setting changes
    for (const [k, v] of Object.entries(patch)) {
      if (this.s[k] === v) continue;
      this.s[k] = v;
      if (COMMAND[k] && !this.gliding) this.view.onCommand?.(COMMAND[k](this.s));
    }
    this.label();
  }

  label() {
    const { s } = this, set = (at, text, angle) => {
      const k = this.node.querySelector(`[data-at="${at}"]`);
      k.setAttribute('aria-valuetext', text); k.setAttribute('aria-valuenow', String(+s[at].toPrecision(3)));
      k.style.setProperty('--turn', `${angle}deg`); k.closest('.dial').querySelector('output').textContent = text;
    };
    for (const n of [1, 2]) {
      set(`v${n}`, unit(s[`v${n}`] * s[`x${n}`], 'V'), -near(VOLTS, s[`v${n}`]) * 30);
      set(`p${n}`, `${s[`p${n}`] > 0 ? '+' : ''}${+s[`p${n}`].toFixed(1)}`, s[`p${n}`] * 36);
      this.toggle(`c${n}`, s[`c${n}`], s[`c${n}`] === 'AC'); this.toggle(`x${n}`, `${s[`x${n}`]}x`, s[`x${n}`] === 10);
      this.toggle(`on${n}`, this.w[n] ? `CH${n}` : 'No cable', s[`on${n}`] && !!this.w[n]);
    }
    set('t', unit(s.t, 's'), -near(TIMES, s.t) * 30); set('h', `${+s.h.toFixed(1)}`, s.h * 36);
    set('level', unit(s.level * s[`x${s.src}`], 'V'), (s.level / s[`v${s.src}`]) * 50);
    this.toggle('src', `CH${s.src}`); this.toggle('slope', s.slope > 0 ? 'Rising' : 'Falling');
    this.toggle('cur', { off: 'Cursors', time: 'Time cursors', volts: 'Volt cursors' }[s.cur], s.cur !== 'off'); this.toggle('meas', 'Measure', s.meas);
    this.tube.setAttribute('aria-label', this.describe());
  }

  toggle(at, text, on) { const b = this.node.querySelector(`[data-toggle="${at}"]`); b.textContent = text; if (on !== undefined) b.setAttribute('aria-pressed', !!on); }

  describe() {
    const { s } = this, c = this.reading();
    return `Scope screen. ${[1, 2].filter((n) => s[`on${n}`] && this.w[n]).map((n) => `Channel ${n}, ${unit(s[`v${n}`] * s[`x${n}`], 'V')} per division`).join('. ')}. ${unit(s.t, 's')} per division. ${this.start() === null ? 'Not triggered' : 'Triggered'}.${c ? ` Cursors: ${c}.` : ''}`;
  }

  reading() {
    const { s } = this;
    if (s.cur === 'time') { const dt = Math.abs(s.b - s.a) * s.t; return `ΔT ${unit(dt, 's')}`; }
    if (s.cur === 'volts') return `ΔV ${unit(Math.abs(s.b - s.a) * s[`v${s.cc}`] * s[`x${s.cc}`], 'V')}`;
    return '';
  }

  // ---- your hands on the panel

  wire() {
    const q = (sel) => this.node.querySelectorAll(sel);
    const grab = () => { if (this.playing) { this.playing = null; this.view.tutor.stop(); this.reach(null); this.view.scopeChips(); } };
    q('.knob').forEach((k) => {
      const { at } = k.dataset;
      const turn = (n) => { grab(); this.nudge(at, n); };
      let from = null, done = 0;
      k.addEventListener('pointerdown', (e) => { e.preventDefault(); k.focus(); k.setPointerCapture(e.pointerId); from = [e.clientX, e.clientY]; done = 0; });
      k.addEventListener('pointermove', (e) => {
        if (!from) return;
        const n = Math.trunc((e.clientX - from[0] + from[1] - e.clientY) / 13);
        if (n !== done) { turn(n - done); done = n; }
      });
      k.addEventListener('pointerup', (e) => { // a plain click turns one step, left half or right half
        if (from && !done) { const r = k.getBoundingClientRect(); turn(e.clientX < r.left + r.width / 2 ? -1 : 1); }
        from = null;
      });
      k.addEventListener('pointercancel', () => { from = null; });
      k.addEventListener('wheel', (e) => { e.preventDefault(); turn(e.deltaY < 0 ? 1 : -1); }, { passive: false });
      k.addEventListener('keydown', (e) => {
        const n = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 5, PageDown: -5 }[e.key];
        if (n) { e.preventDefault(); turn(n); }
      });
    });
    q('[data-toggle]').forEach((b) => { b.onclick = () => { grab(); this.flip(b.dataset.toggle); }; });
    this.node.querySelector('[data-auto]').onclick = () => (this.fix ? this.fix.show() : this.measure('setup'));
    let held = null;
    const spot = (e) => { const r = this.tube.getBoundingClientRect(), g = this.grid; return this.s.cur === 'time' ? (e.clientX - r.left - g.x) / g.dx - 5 : 4 - (e.clientY - r.top - g.y) / g.dy; };
    this.tube.addEventListener('pointerdown', (e) => {
      if (this.s.cur === 'off') return;
      const at = spot(e);
      grab();
      held = Math.abs(at - this.s.a) <= Math.abs(at - this.s.b) ? 'a' : 'b';
      this.tube.setPointerCapture(e.pointerId);
    });
    this.tube.addEventListener('pointermove', (e) => { if (held) { const lim = this.s.cur === 'time' ? 5 : 4; this.put({ [held]: fine(clamp(spot(e), -lim, lim)) }); this.touched(held); } });
    this.tube.addEventListener('pointerup', () => { held = null; });
    this.tube.addEventListener('keydown', (e) => {
      const n = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[e.key];
      if (!n || this.s.cur === 'off') return;
      e.preventDefault(); grab();
      const c = e.shiftKey ? 'b' : 'a';
      this.put({ [c]: fine(clamp(this.s[c] + n * 0.05, -5, 5)) }); this.touched(c);
    });
  }

  nudge(at, n) { // clockwise makes the wave taller, wider or higher
    const { s } = this;
    if (at[0] === 'v' || at === 't') { const list = at === 't' ? TIMES : VOLTS; this.put({ [at]: list[clamp(near(list, s[at]) - n, 0, list.length - 1)] }); }
    else if (at === 'level') this.put({ level: +(s.level + n * 0.1 * s[`v${s.src}`]).toPrecision(4) });
    else this.put({ [at]: fine(clamp(s[at] + n * 0.2, -40, 40)) });
    this.changed(at);
  }

  flip(at) {
    const { s } = this, n = at.at(-1);
    if (/^(on|c|x)1$/.test(at) && !this.w[1]) { this.view.tutor.ask('Why is channel 1 empty?'); return; }
    if (at[0] === 'o' || at === 'meas') this.put({ [at]: !s[at] });
    else if (at === 'cur') { const next = { off: 'volts', volts: 'time', time: 'off' }[s.cur]; this.put({ cur: next, ...(next === 'volts' ? { a: 2, b: -2, cc: s.on2 ? 2 : 1 } : { a: -2, b: 2 }) }); }
    else if (at === 'src') this.put({ src: s.src === 1 && this.w[2] ? 2 : this.w[1] ? 1 : 2 });
    else if (at === 'slope') this.put({ slope: -s.slope });
    else if (at[0] === 'c') this.put({ [`c${n}`]: s[`c${n}`] === 'DC' ? 'AC' : 'DC' });
    else this.put({ [`x${n}`]: s[`x${n}`] === 1 ? 10 : 1 });
    this.changed(at);
  }

  touched(at) { if (at) { this.byHand = true; this.fix?.touch(at); } }

  changed(at) {
    this.touched(at);
    clearTimeout(this.soon);
    if (this.fix) this.soon = setTimeout(() => this.fix?.look(), 260);
  }

  // ---- the tutor's hand

  reach(at) {
    const to = at && this.node.querySelector(at === 'auto' ? '[data-auto]' : ['a', 'b'].includes(at) ? '.tube' : `[data-at="${at}"], [data-toggle="${at}"]`);
    this.hand.hidden = !to; this.hand.dataset.at = at || '';
    if (!to || to === this.tube) { this.hand.hidden = true; return wait(120); }
    const r = to.getBoundingClientRect(), o = this.node.getBoundingClientRect(), pad = 4;
    Object.assign(this.hand.style, { left: `${r.left - o.left - pad}px`, top: `${r.top - o.top - pad}px`, width: `${r.width + 2 * pad}px`, height: `${r.height + 2 * pad}px`, borderRadius: to.classList.contains('knob') ? '50%' : '12px' });
    return wait(calm() ? 0 : 420);
  }

  async turnTo(patch) { // like a person: click by click, and slide what slides
    const live = this.playing, lists = { v1: VOLTS, v2: VOLTS, t: TIMES };
    const flat = Object.entries(patch).filter(([k, v]) => typeof v !== 'number' || ['x1', 'x2', 'src', 'cc', 'slope'].includes(k));
    if (flat.length) this.put({ ...Object.fromEntries(flat), ...(patch.cur && patch.cur !== 'off' ? { a: patch.cur === 'time' ? -5 : 4, b: patch.cur === 'time' ? 5 : -4 } : {}) });
    const clicks = Object.keys(patch).filter((k) => lists[k]);
    const slides = Object.keys(patch).filter((k) => ['p1', 'p2', 'h', 'level', 'a', 'b'].includes(k));
    let more = clicks.length > 0;
    while (more) {
      more = false;
      for (const k of clicks) {
        const now = near(lists[k], this.s[k]), to = near(lists[k], patch[k]);
        if (now !== to) { this.put({ [k]: lists[k][now + Math.sign(to - now)] }); more = true; }
      }
      if (more && !calm()) await wait(150);
      if (this.playing !== live || this.dead) return;
    }
    if (!slides.length) return;
    const from = Object.fromEntries(slides.map((k) => [k, this.s[k]])), t0 = performance.now(), long = calm() ? 1 : 620;
    this.gliding = true;
    for (let k = 0; k < 1;) {
      await new Promise(requestAnimationFrame);
      if (this.playing !== live || this.dead) { this.gliding = false; return; }
      k = Math.min(1, (performance.now() - t0) / long);
      const ease = 1 - (1 - k) ** 3;
      this.put(Object.fromEntries(slides.map((q) => [q, k === 1 ? patch[q] : from[q] + (patch[q] - from[q]) * ease])));
    }
    this.gliding = false;
    slides.forEach((k) => COMMAND[k] && this.view.onCommand?.(COMMAND[k](this.s)));
  }

  async measure(id) {
    const { tutor } = this.view, me = (this.playing = {}), live = () => this.playing === me && !this.dead;
    tutor.stop();
    if (id === 'setup' || !this.fix) this.byHand = false;
    let plan;
    try { plan = await this.api({ measure: id, state: this.s }); } catch (e) { notify(e.message); this.playing = null; return; }
    if (!live()) return;
    for (const step of plan.steps) {
      const spoken = step.say ? tutor.say(step.say, { clip: step.clips?.say, chips: [{ label: 'Stop', run: () => { this.playing = null; tutor.stop(); this.reach(null); this.view.scopeChips(); } }] }) : true;
      await this.reach(step.at);
      if (!live()) return;
      await this.turnTo(step.do);
      if (!(await spoken) || !live()) return;
      await wait(180);
      if (!live()) return;
    }
    this.playing = null;
    this.reach(null);
    this.changed();
    if (plan.result) this.view.log.push({ kind: 'scope', ...plan.result, settings: this.view.settings() });
    this.view.scopeSaid(id, plan);
  }

  // ---- drawing

  place() { // where the probe cables arrive
    const r = this.node.getBoundingClientRect(), o = this.view.stage.getBoundingClientRect(), x = r.left - o.left;
    if (this.w) this.view.paper.jacks = { in: this.w[1] ? [x, r.top - o.top + r.height * 0.36] : null, out: [x, r.top - o.top + r.height * 0.64], colors: { in: INK[1], out: INK[2] } };
  }

  wave(n) {
    const v = this.w[n], mean = v.reduce((a, b) => a + b, 0) / v.length, off = this.s[`c${n}`] === 'AC' ? mean : 0;
    return (p) => { const x = (((p % 1) + 1) % 1) * v.length, i = Math.floor(x), k = x - i; return v[i % v.length] * (1 - k) + v[(i + 1) % v.length] * k - off; };
  }

  start() { // the phase where the sweep starts, or null when nothing triggers it
    const { s } = this, raw = this.w[s.src];
    if (!raw) return null;
    const get = this.wave(s.src), n = raw.length;
    for (let k = 0; k <= n; k++) {
      const a = (get(k / n) - s.level) * s.slope, b = (get((k + 1) / n) - s.level) * s.slope;
      if (a < 0 && b >= 0) return (k + a / (a - b)) / n;
    }
    return null;
  }

  sweep(cols) {
    const { s, w } = this, start = this.start(), at = start ?? Math.random(), per = (10 * s.t) / w.period, out = { at: performance.now(), locked: start !== null };
    for (const n of [1, 2]) {
      if (!s[`on${n}`] || !w[n]) continue;
      const get = this.wave(n), many = Math.min(24, Math.ceil((per / cols) * 40)), lo = new Float32Array(cols), hi = new Float32Array(cols);
      for (let c = 0; c < cols; c++) {
        let a = 99, b = -99;
        for (let q = 0; q < Math.max(1, many); q++) {
          const y = get(at + ((((c + q / many) / cols) * 10 - 5 - s.h) * s.t) / w.period) / s[`v${n}`] + s[`p${n}`] + (Math.random() + Math.random() - 1) * 0.045;
          if (y < a) a = y;
          if (y > b) b = y;
        }
        lo[c] = a; hi[c] = b;
      }
      out[n] = { lo, hi };
    }
    return out;
  }

  tick(now) {
    if (this.dead) return;
    this.raf = requestAnimationFrame(this.tick);
    if (document.hidden) return;
    const c = this.tube, W = c.clientWidth, H = c.clientHeight, d = Math.min(2, devicePixelRatio || 1);
    if (!W) return;
    if (c.width !== Math.round(W * d) || c.height !== Math.round(H * d)) { c.width = Math.round(W * d); c.height = Math.round(H * d); }
    if (now - this.lastSweep > (calm() ? 500 : 62) || this.dirty) {
      this.lastSweep = now;
      const s = this.sweep(Math.round(W / 1.5));
      this.sweeps = s.locked ? [s] : [...this.sweeps.slice(-3), s];
    }
    const x = c.getContext('2d'), { s } = this;
    x.setTransform(d, 0, 0, d, 0, 0);
    x.fillStyle = '#0c1619'; x.fillRect(0, 0, W, H);
    const g = (this.grid = { x: 12, y: 32, dx: (W - 24) / 10, dy: (H - 66) / 8 }), X = (v) => g.x + (v + 5) * g.dx, Y = (v) => g.y + (4 - v) * g.dy;
    x.lineWidth = 1;
    for (let k = -5; k <= 5; k++) { x.strokeStyle = k ? 'rgba(190,220,210,.15)' : 'rgba(190,220,210,.36)'; x.beginPath(); x.moveTo(X(k), Y(4)); x.lineTo(X(k), Y(-4)); x.stroke(); }
    for (let k = -4; k <= 4; k++) { x.strokeStyle = k ? 'rgba(190,220,210,.15)' : 'rgba(190,220,210,.36)'; x.beginPath(); x.moveTo(X(-5), Y(k)); x.lineTo(X(5), Y(k)); x.stroke(); }

    x.save(); x.beginPath(); x.rect(X(-5), Y(4), 10 * g.dx, 8 * g.dy); x.clip();
    x.lineJoin = 'round';
    this.sweeps.forEach((w, k) => {
      const old = this.sweeps.length - 1 - k;
      x.globalAlpha = 0.85 ** old * (old ? 0.4 : 1);
      for (const n of [1, 2]) {
        const q = w[n];
        if (!q) continue;
        const cols = q.lo.length;
        const path = () => { x.beginPath(); for (let c2 = 0; c2 < cols; c2++) { const px = X((c2 / cols) * 10 - 5); if (q.hi[c2] - q.lo[c2] > 0.12) { x.lineTo(px, Y(q.lo[c2])); x.lineTo(px, Y(q.hi[c2])); } else x.lineTo(px, Y((q.lo[c2] + q.hi[c2]) / 2)); } };
        path(); x.strokeStyle = GLOW[n]; x.lineWidth = 7; x.stroke();
        x.strokeStyle = INK[n]; x.lineWidth = 2; x.stroke();
      }
    });
    x.globalAlpha = 1;
    if (s.cur !== 'off') this.paintCursors(x, X, Y, g);
    x.restore();
    this.paintMarks(x, X, Y, W, H);
  }

  paintCursors(x, X, Y, g) {
    const { s } = this;
    x.strokeStyle = '#f2f7f2'; x.lineWidth = 1.5; x.fillStyle = '#f2f7f2'; x.font = '600 13px Bricolage, sans-serif'; x.textBaseline = 'middle';
    for (const k of ['a', 'b']) {
      x.setLineDash([7, 5]); x.beginPath();
      if (s.cur === 'time') { x.moveTo(X(s[k]), Y(4)); x.lineTo(X(s[k]), Y(-4)); } else { x.moveTo(X(-5), Y(s[k])); x.lineTo(X(5), Y(s[k])); }
      x.stroke(); x.setLineDash([]);
      const name = k.toUpperCase();
      if (s.cur === 'time') { x.textAlign = s[k] > 4.6 ? 'right' : 'left'; x.fillText(name, X(s[k]) + (s[k] > 4.6 ? -6 : 6), Y(-3.7)); } else { x.textAlign = 'left'; x.fillText(name, X(-4.9), Y(s[k]) + (s[k] > 3.5 ? 12 : -10)); }
    }
    const text = this.reading(), dt = Math.abs(s.b - s.a) * s.t, sub = s.cur === 'time' && dt ? `1/ΔT ${unit(1 / dt, 'Hz').replace(/^(\d{4,}) Hz/, (_, v) => `${+(v / 1000).toPrecision(3)} kHz`)}` : `CH${s.cc}`;
    x.font = '640 22px Bricolage, sans-serif'; x.textAlign = 'right';
    const w = Math.max(x.measureText(text).width, 90) + 24, right = X(5) - 8, top = g.y + 8;
    x.fillStyle = 'rgba(12,22,25,.86)'; x.strokeStyle = 'rgba(242,247,242,.5)'; x.lineWidth = 1;
    x.beginPath(); x.roundRect(right - w, top, w, 50, 6); x.fill(); x.stroke();
    x.fillStyle = '#f2f7f2'; x.fillText(text, right - 12, top + 18);
    x.font = '500 13px Bricolage, sans-serif'; x.fillStyle = s.cur === 'volts' ? INK[s.cc] : '#b9cbc4'; x.fillText(sub, right - 12, top + 38);
  }

  paintMarks(x, X, Y, W, H) {
    const { s, w } = this, locked = this.start() !== null;
    x.textBaseline = 'middle'; x.font = '600 14px Bricolage, sans-serif'; x.textAlign = 'left';
    x.fillStyle = locked ? '#6fe0a2' : '#ff9d6b'; x.fillText(locked ? 'Triggered' : 'Waiting for the trigger', 12, 16);
    x.textAlign = 'right'; x.fillStyle = '#dfeae5'; x.fillText(`${unit(s.t, 's')} per division`, W - 12, 16);
    for (const n of [1, 2]) { // where zero volts is
      if (!s[`on${n}`] || !w[n]) continue;
      const y = Y(clamp(s[`p${n}`], -3.9, 3.9));
      x.fillStyle = INK[n]; x.beginPath(); x.moveTo(1, y - 7); x.lineTo(7, y - 7); x.lineTo(13, y); x.lineTo(7, y + 7); x.lineTo(1, y + 7); x.fill();
    }
    if (w[s.src]) { // the trigger level, on the scale of its channel
      const y = Y(clamp(s.level / s[`v${s.src}`] + s[`p${s.src}`], -4, 4));
      x.fillStyle = locked ? INK[s.src] : '#ff9d6b'; x.beginPath(); x.moveTo(W - 1, y - 7); x.lineTo(W - 7, y - 7); x.lineTo(W - 13, y); x.lineTo(W - 7, y + 7); x.lineTo(W - 1, y + 7); x.fill();
    }
    x.textAlign = 'left';
    let at = 12;
    for (const n of [1, 2]) {
      if (!s[`on${n}`] || !w[n]) continue;
      let text = `CH${n}  ${unit(s[`v${n}`] * s[`x${n}`], 'V')}${s[`c${n}`] === 'AC' ? '  AC' : ''}${s[`x${n}`] === 10 ? '  10x' : ''}`;
      if (s.meas) {
        const v = w[n].map((q, k) => this.wave(n)(k / w[n].length)), lo = Math.min(...v), hi = Math.max(...v), edge = (q) => Math.abs(q / s[`v${n}`] + s[`p${n}`]) > 4;
        text += `   ${edge(lo) || edge(hi) ? 'off screen' : `${unit((hi - lo) * s[`x${n}`], 'V')}pp`}`;
      }
      x.fillStyle = INK[n]; x.fillText(text, at, H - 16);
      at += x.measureText(text).width + 26;
    }
  }
}

// ---- the student fixes what the tutor broke

export class Fix {
  constructor(scope, host, done) { this.scope = scope; this.host = host; this.done = done; this.at = 0; this.total = 0; this.hints = 0; }

  async start() {
    this.game = await this.scope.api({ deal: Math.floor(Math.random() * 1e6) });
    this.scope.fix = this;
    this.round();
  }

  async round() {
    const { scope } = this, r = this.game.rounds[this.at], me = (scope.playing = {});
    this.moves = 0; this.last = null; this.hinted = 0; this.solved = false; this.wrong = [];
    scope.reach(null);
    this.host.innerHTML = '';
    const t = el(`<div class="round"><p class="count" aria-label="Round ${this.at + 1} of 3">${[0, 1, 2].map((k) => `<i class="${k < this.at ? 'was' : k === this.at ? 'is' : ''}"></i>`).join('')}</p>
      <p><b>${r.kinds.length === 1 ? 'One setting is wrong.' : 'Two settings are wrong.'}</b> <span data-moves></span></p>
      <button type="button" data-hint>Give me a hint</button><button type="button" data-stop>Stop</button></div>`);
    t.querySelector('[data-hint]').onclick = () => this.hint();
    t.querySelector('[data-stop]').onclick = () => this.leave();
    this.host.append(t);
    this.panel = t;
    const { cur, ...rest } = r.state;
    scope.put({ cur });
    await scope.turnTo(rest);
    if (scope.playing !== me) return;
    scope.playing = null;
    scope.view.tutor.say(r.kinds.length === 1 ? 'I turned one thing it should not be. Get the picture back.' : 'Now two things at once. Get the picture back.', { clip: r.kinds.length === 1 ? 'scope-fix-one' : 'scope-fix-two', chips: [] });
    this.look();
  }

  touch(at) {
    if (this.solved) return;
    if (at !== this.last) { this.moves++; this.last = at; this.panel.querySelector('[data-moves]').textContent = `${this.moves} ${this.moves === 1 ? 'control' : 'controls'} touched`; }
    this.scope.reach(null);
  }

  async look() {
    if (this.solved || this.scope.playing) return;
    const ask = (this.asking = {}), { wrong } = await this.scope.api({ state: this.scope.s });
    if (ask !== this.asking || this.solved) return;
    this.wrong = wrong;
    if (this.moves && wrong.length === 1 && this.game.rounds[this.at].kinds.length > 1) this.panel.querySelector('b').textContent = 'One fixed, one to go.';
    if (!wrong.length && this.moves) this.win();
  }

  hint() {
    const w = this.wrong[0], { tutor } = this.scope.view;
    if (!w) return;
    const p = this.game.parts[w.id];
    const about = w.id + w.at;
    this.hinted = this.hintFor === about ? this.hinted + 1 : 1;
    this.hintFor = about; this.hints++;
    if (this.hinted === 1) tutor.say(p.ask, { clip: p.clips?.ask, chips: [] });
    else if (this.hinted === 2) { this.scope.reach(w.at); tutor.say(p.say, { clip: p.clips?.say, chips: [] }); }
    else this.show();
  }

  async show() { // the tutor does it, and that is fine too
    this.panel.querySelector('b').textContent = 'Watch what I turn.'; this.panel.querySelector('[data-moves]').textContent = '';
    this.solved = true; this.shown = (this.shown || 0) + 1;
    await this.scope.measure('setup');
  }

  win() {
    this.solved = true;
    this.total++;
    const { tutor } = this.scope.view, r = this.game.rounds[this.at], why = this.game.parts[r.kinds.at(-1)];
    this.scope.reach(null);
    this.panel.querySelector('b').textContent = `Fixed with ${this.moves} ${this.moves === 1 ? 'control' : 'controls'}.`;
    this.panel.querySelector('[data-moves]').textContent = '';
    this.next();
    tutor.say(why.why, { clip: why.clips?.why, chips: [] });
  }

  next() {
    const last = this.at === 2, b = el(`<button type="button" class="main">${last ? 'Finish' : 'Next round'}</button>`);
    b.onclick = () => { if (last) this.leave(true); else { this.at++; this.round(); } };
    this.panel.querySelector('[data-hint]')?.replaceWith(b);
    b.focus();
  }

  leave(finished) {
    this.scope.fix = null; this.scope.playing = null; this.scope.reach(null);
    if (this.total) this.scope.view.log.push({ kind: 'fix', solved: this.total, of: finished ? 3 : this.at + 1, hints: this.hints });
    this.done(finished, this.total);
  }
}


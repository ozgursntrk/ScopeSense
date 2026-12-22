// Sign in, the three running circuits, and moving between them.

import { LabView, MODES } from './lab.js';
import { call, calm, el, esc, notify, signIn, signOut, who } from './net.js';
import { voltColor } from './paper.js';
import { Tutor, soundToggle } from './tutor.js';
import { setVoices } from './voice.js';

const view = document.getElementById('view'), bar = document.getElementById('bar'), dock = document.getElementById('tutor');
const LOGO = '<img src="/static/bench/mark.svg" alt="" width="30" height="30">';
let data = null, tutor = null, current = null, strips = [];

function change(render) {
  if (!document.startViewTransition || calm()) { render(); return Promise.resolve(); }
  const t = document.startViewTransition(render);
  t.ready.catch(() => {}); t.finished.catch(() => {}); // a newer transition may replace this one
  return t.updateCallbackDone;
}

// ---- small running traces for the sign-in page and the home strips

class Strip {
  constructor(canvas, sim, { volts, speed = 120, cycle = 2 }) {
    Object.assign(this, { canvas, sim, volts, speed, cycle, t: Math.random() * 3, rate: 1, want: 1 });
  }

  paint(dt) {
    const c = this.canvas, w = c.clientWidth, h = c.clientHeight, d = Math.min(2, devicePixelRatio || 1);
    if (!w) return;
    if (c.width !== Math.round(w * d) || c.height !== Math.round(h * d)) { c.width = w * d; c.height = h * d; }
    this.rate += (this.want - this.rate) * 0.08;
    if (!calm()) this.t += dt * this.rate;
    const x = c.getContext('2d'), mid = h / 2, k = (h * 0.4) / this.volts, n = this.sim.in.length, step = 28;
    x.setTransform(d, 0, 0, d, 0, 0); x.clearRect(0, 0, w, h);
    const shift = (this.t * this.speed) % step;
    x.strokeStyle = '#d3dfcf'; x.lineWidth = 1;
    for (let q = w - shift; q > 0; q -= step) { x.beginPath(); x.moveTo(q, 0); x.lineTo(q, h); x.stroke(); }
    for (let q = mid % step; q < h; q += step) { x.beginPath(); x.moveTo(0, q); x.lineTo(w, q); x.stroke(); }
    const line = (a) => { x.beginPath(); for (let q = 0; q <= w; q += 3) { const p = ((((this.t - (w - q) / this.speed) / this.cycle) % 1 + 1) % 1) * n, i = Math.floor(p), f = p - i; x.lineTo(q, mid - (a[i % n] * (1 - f) + a[(i + 1) % n] * f) * k); } x.stroke(); };
    x.lineJoin = 'round';
    x.strokeStyle = '#73857f'; x.lineWidth = 1.75; line(this.sim.in);
    const g = x.createLinearGradient(0, mid - this.volts * k * 0.8, 0, mid + this.volts * k * 0.8);
    for (const q of [1, 0.5, 0.15, 0, -0.15, -0.5, -1]) g.addColorStop((1 - q) / 2, voltColor(q));
    x.strokeStyle = g; x.lineWidth = 4.5; line(this.sim.out);
  }
}
let last = performance.now();
(function loop(now) {
  const dt = Math.min(0.05, (now - last) / 1000) || 0;
  last = now;
  strips.forEach((s) => s.paint(dt));
  requestAnimationFrame(loop);
})(last);

// ---- sign in

function login(message = '') {
  current?.leave(); current = null;
  tutor?.close(); tutor = null; data = null;
  bar.innerHTML = ''; bar.hidden = true;
  view.className = 'signin';
  view.innerHTML = `<canvas aria-hidden="true"></canvas><form>
    <p class="brand">${LOGO}ScopeSense</p>
    <h1>Follow the signal.</h1>
    <label>Username<input name="username" autocomplete="username" value="student" required></label>
    <label>Password<input name="password" type="password" autocomplete="current-password" required autofocus></label>
    <p class="wrong" role="alert">${esc(message)}</p>
    <button class="main" type="submit">Sign in</button>
    <p class="hint">Demo accounts: student or instructor, password Scope471!</p></form>`;
  const n = 256, wave = (a, p) => Array.from({ length: n }, (_, k) => a * Math.sin((k / n) * 2 * Math.PI + p));
  strips = [new Strip(view.querySelector('canvas'), { in: wave(1, 0), out: wave(0.847, -0.561) }, { volts: 1.3, speed: 150, cycle: 2.6 })];
  view.querySelector('form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = e.target, b = f.querySelector('button');
    b.disabled = true;
    try { await signIn(f.username.value.trim(), f.password.value); await start(); } catch (x) { f.querySelector('.wrong').textContent = x.message; b.disabled = false; }
  });
}

async function start() {
  if (!who()) { login(); return; }
  if (who().staff) { location.replace('/classic/'); return; }
  data = await call('tutor');
  setVoices(data.voices, data.speaks);
  tutor = new Tutor(dock);
  route(true);
}

// ---- home

function header(lab) {
  bar.hidden = false;
  bar.className = lab ? 'in-lab' : '';
  bar.innerHTML = lab
    ? `<a class="brand" href="#/" aria-label="All labs">${LOGO}<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></a><h1>${esc(lab.title)}</h1>
       <nav class="modes" aria-label="Lab mode">${MODES.map(([id, n]) => `<a href="#/${lab.key}/${id}" data-mode="${id}">${n}</a>`).join('')}<i></i></nav><div class="right"></div>`
    : `<a class="brand" href="#/">${LOGO}ScopeSense</a><div class="right"></div>`;
  const menu = el(`<details class="menu"><summary aria-label="Account">${esc((data.name || 'S')[0].toUpperCase())}</summary><div><p>${esc(data.name)}</p><a href="/classic/">All labs, classic view</a><button type="button" data-forget>Forget my progress</button><button type="button">Sign out</button></div></details>`);
  menu.querySelector('[data-forget]').onclick = () => {
    try { Object.keys(localStorage).filter((k) => k.startsWith('bench:')).forEach((k) => localStorage.removeItem(k)); } catch { /* private window */ }
    menu.open = false; notify('Forgotten. We start fresh.');
  };
  menu.querySelector('button:last-child').onclick = () => { signOut(); location.hash = ''; login(); };
  bar.querySelector('.right').append(soundToggle(), menu);
}

function home() {
  current?.leave(); current = null;
  header();
  view.className = 'home';
  view.innerHTML = `<div class="top"><h1>${['No', 'One', 'Two', 'Three', 'Four', 'Five'][data.labs.length]} circuit${data.labs.length === 1 ? '' : 's'}, running right now.</h1><a href="/classic/">More labs and exams</a></div><div class="strips">${data.labs.map((l) => `
    <a class="strip" href="#/${l.key}/learn" data-key="${l.key}"><div><h2>${esc(l.title)}</h2><p>${esc(l.question)}</p></div><span><canvas aria-hidden="true"></canvas></span></a>`).join('')
    || '<p class="none">No practice labs are open. Ask your instructor to publish one, or use the classic view.</p>'}</div>`;
  strips = data.labs.map((l, k) => {
    const node = view.querySelectorAll('.strip')[k], sim = l.preview || l.sim;
    const s = new Strip(node.querySelector('canvas'), sim, { volts: l.preview ? 3.2 : l.volts, cycle: [2.2, 2.6, 2.4, 3, 2.8][k] || 2.5 });
    node.addEventListener('pointerenter', () => { s.want = 2; });
    node.addEventListener('pointerleave', () => { s.want = 1; });
    return s;
  });
  tutor.scene = null;
  tutor.stop();
  tutor.say('Pick a circuit, or tell me what you want to learn.', { quiet: true, chips: ['Teach me how a diode works', 'How does a power supply work?', 'Explain the transistor'] });
  tutor.perform = async (actions) => {
    const to = actions.find((a) => a.lab);
    if (!to) return false;
    location.hash = `#/${to.lab}/learn`;
    if (actions.some((a) => a.lesson)) { startLesson = true; return true; }
    return true;
  };
}
let startLesson = false;

// ---- moving around

async function route(first) {
  const [, key, mode = 'learn'] = location.hash.split('/');
  const lab = data?.labs.find((l) => l.key === key);
  if (!data) return;
  if (!lab) {
    const from = current?.key;
    if (from) view.querySelector('.stage')?.style.setProperty('view-transition-name', 'sheet');
    await change(() => { home(); if (from) view.querySelector(`[data-key="${from}"] canvas`)?.style.setProperty('view-transition-name', 'sheet'); });
    return;
  }
  const to = MODES.some(([id]) => id === mode) ? mode : 'learn';
  if (current?.key === key) { current.go(to); return; }
  view.querySelectorAll('.strip canvas').forEach((c) => { c.style.viewTransitionName = ''; });
  view.querySelector(`.strip[data-key="${key}"] canvas`)?.style.setProperty('view-transition-name', 'sheet');
  const enter = () => {
    current?.leave();
    strips = [];
    header(lab);
    current = new LabView(lab, { tutor, name: data.name, game: data.game });
    current.onMode = (m) => {
      const links = [...bar.querySelectorAll('[data-mode]')], k = links.findIndex((a) => a.dataset.mode === m);
      links.forEach((a, q) => (q === k ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
      bar.querySelector('.modes').style.setProperty('--at', k);
      if (location.hash !== `#/${key}/${m}`) history.replaceState(null, '', `#/${key}/${m}`);
    };
    tutor.perform = async (actions) => {
      const go = actions.find((a) => a.lab && a.lab !== key);
      if (go) { startLesson = actions.some((a) => a.lesson); location.hash = `#/${go.lab}/learn`; return true; }
      return current.perform(actions);
    };
    view.className = 'in-lab';
    view.replaceChildren(current.node);
    current.stage.style.viewTransitionName = 'sheet';
    current.mount(to);
  };
  if (first) enter(); else await change(enter);
  scrollTo(0, 0);
  if (startLesson) { startLesson = false; setTimeout(() => current?.play(), 700); }
}

addEventListener('hashchange', () => route());
addEventListener('signed-out', () => login('Your session ended. Sign in again.'));
addEventListener('unhandledrejection', (e) => { if (e.reason?.message && e.reason.name !== 'AbortError') notify(e.reason.message); });
start().catch((e) => { signOut(); login(e.message); });

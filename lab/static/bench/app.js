// Sign in, the shelf with every lab, and moving between their circuits.

import { reached } from './desk.js';
import { LabView } from './lab.js';
import { call, calm, el, esc, notify, signIn, signOut, who } from './net.js';
import { voltColor } from './paper.js';
import { Teach } from './teach.js';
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
  constructor(canvas, sim, { volts, speed = 120, cycle = 2, thin = false }) {
    this.thin = thin; this.seen = true;
    Object.assign(this, { canvas, sim, volts, speed, cycle, t: Math.random() * 3, rate: 1, want: 1 });
  }

  paint(dt) {
    const c = this.canvas, w = c.clientWidth, h = c.clientHeight, d = Math.min(2, devicePixelRatio || 1);
    if (!w || !this.seen) return;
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
    x.strokeStyle = '#73857f'; x.lineWidth = this.thin ? 1.25 : 1.75; line(this.sim.in);
    const g = x.createLinearGradient(0, mid - this.volts * k * 0.8, 0, mid + this.volts * k * 0.8);
    for (const q of [1, 0.5, 0.15, 0, -0.15, -0.5, -1]) g.addColorStop((1 - q) / 2, voltColor(q));
    x.strokeStyle = g; x.lineWidth = this.thin ? 3.25 : 4.5; line(this.sim.out);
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
  if (who().staff) {
    const page = new Teach(view);
    data = await page.open();
    strips = []; dock.hidden = true;
    header(null, true);
    return;
  }
  data = await call('tutor');
  if (data.labs.some((l) => !l.circuits)) throw Error('An older ScopeSense window is still open. Close every black ScopeSense window, then start it again.');
  setVoices(data.voices, data.speaks);
  tutor = new Tutor(dock);
  route(true);
}

// ---- home

function header(lab, staff = false) {
  bar.hidden = false;
  bar.className = lab ? 'in-lab' : '';
  bar.innerHTML = lab
    ? `<a class="brand" href="#/" aria-label="All labs">${LOGO}<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></a>
       <h1 title="${esc(lab.title)}">${lab.number ? `<small>${esc(lab.number)}</small>` : ''}${esc(lab.title)}</h1><nav class="modes" aria-label="Pages of this circuit"></nav><div class="right"><span class="kind ${lab.mode}">${lab.mode === 'exam' ? 'Exam' : 'Practice'}</span></div>`
    : `<a class="brand" href="#/">${LOGO}ScopeSense</a><div class="right">${staff ? '<span class="kind">Instructor</span>' : ''}</div>`;
  const menu = el(`<details class="menu"><summary aria-label="Account">${esc((data.name || 'S')[0].toUpperCase())}</summary><div><p>${esc(data.name)}</p>${staff ? '<a href="/classic/">Edit labs and circuits</a>' : '<button type="button" data-forget>Forget my progress</button>'}<button type="button">Sign out</button></div></details>`);
  if (!staff) menu.querySelector('[data-forget]').onclick = () => {
    try { Object.keys(localStorage).filter((k) => k.startsWith('bench:')).forEach((k) => localStorage.removeItem(k)); } catch { /* private window */ }
    menu.open = false; notify('Forgotten. We start fresh. Your saved readings stay.');
  };
  menu.querySelector('button:last-child').onclick = () => { signOut(); location.hash = ''; login(); };
  bar.querySelector('.right').append(...(staff ? [] : [soundToggle()]), menu);
}

const PEN = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20l1-4L16 5l3 3L8 19z"/></svg>';
const at = (lab, n, mode = '') => `#/${lab.id}/${n}${mode ? `/${mode}` : ''}`;
const nextIn = (lab) => (lab.circuits.find((c) => reached(c) < c.count) || lab.circuits[0]).n;

function row(lab) {
  const exam = lab.mode === 'exam' && !lab.released, p = lab.policy;
  const status = lab.submitted_at ? (lab.released ? 'Results are out' : 'Handed in') : `${lab.circuits.reduce((n, c) => n + reached(c), 0)} of ${lab.count} readings${lab.mode === 'exam' ? '' : ' right'}`;
  const rules = exam ? `${p.max_attempts ? `${p.max_attempts} attempts per reading. ` : ''}${p.max_hints ? `${p.max_hints} hint${p.max_hints > 1 ? 's' : ''}. ` : 'No hints. '}No expected values.` : '';
  return `<li class="shelf ${exam ? 'exam' : ''}" data-lab="${lab.id}"><a class="name" href="${at(lab, nextIn(lab))}">${lab.number ? `<small>${esc(lab.number)}</small>` : ''}<h3>${esc(lab.title)}</h3><p>${status}${rules ? `. ${rules}` : ''}</p></a>
    <div class="runs" style="--cols:${Math.min(4, lab.circuits.length)}">${lab.circuits.map((c) => (c.closed ? `<a class="shut" aria-disabled="true"><b><span>${esc(c.title)}</span></b><i>Closed until you hand in the exam</i></a>` : `<a href="${at(lab, c.n)}" data-n="${c.n}" ${c.key ? `data-key="${c.key}"` : ''} class="${c.count && reached(c) >= c.count ? 'done' : ''}">${c.preview ? '<canvas aria-hidden="true"></canvas>' : `<i>${PEN}</i>`}<b><span>${esc(c.title)}</span></b></a>`)).join('')}</div></li>`;
}

let seen = null;
function home() {
  current?.leave(); current = null;
  header();
  const exams = data.labs.filter((l) => l.mode === 'exam'), practice = data.labs.filter((l) => l.mode !== 'exam');
  const many = practice.reduce((a, l) => a + l.circuits.length, 0);
  view.className = 'home';
  view.innerHTML = `<h1>Your labs</h1>
    ${data.study?.length ? `<section aria-labelledby="study"><h2 id="study">Study with me<span>${data.study.some((s) => s.kind !== 'new') ? 'picked from your own readings and answers' : 'about five minutes each'}</span></h2><ul class="sessions">${data.study.map((s) => `<li><a href="#/${s.key}/study" data-kind="${s.kind}"><small>${esc(s.lab)}</small><h3>${esc(s.title)}</h3><p>${esc(s.why)}</p><b>${{ fix: 'Fix it', again: 'Explain it again', new: 'Start' }[s.kind]}</b></a></li>`).join('')}</ul></section>` : ''}
    ${exams.length ? `<section aria-labelledby="exams"><h2 id="exams">Exam</h2><ul>${exams.map(row).join('')}</ul></section>` : ''}
    <section aria-labelledby="practice"><h2 id="practice">Practice<span>${practice.length} labs, ${many} circuits</span></h2>${practice.length ? `<ul>${practice.map(row).join('')}</ul>` : '<p class="none">No practice labs are open. Ask your instructor to publish one.</p>'}</section>`;
  strips = [];
  seen?.disconnect();
  seen = new IntersectionObserver((all) => all.forEach((e) => { const s = strips.find((q) => q.canvas === e.target); if (s) s.seen = e.isIntersecting; }), { root: view });
  data.labs.forEach((l) => l.circuits.forEach((c, k) => {
    if (!c.preview) return;
    const a = view.querySelector(`[data-lab="${l.id}"] [data-n="${c.n}"]`), canvas = a.querySelector('canvas');
    const s = new Strip(canvas, c.preview, { volts: 1.12, speed: 80, cycle: 1.5 + (k % 3) * 0.2, thin: true });
    a.addEventListener('pointerenter', () => { s.want = 2; });
    a.addEventListener('pointerleave', () => { s.want = 1; });
    strips.push(s); seen.observe(canvas);
  }));
  tutor.scene = null;
  tutor.input.placeholder = 'Ask anything';
  tutor.stop();
  const all = data.labs.flatMap((l) => l.circuits.map((c) => ({ l, c }))), last = all.filter((q) => q.c.last && !q.l.submitted_at && reached(q.c) < q.c.count).sort((a, b) => (a.c.last < b.c.last ? 1 : -1))[0];
  tutor.say('Pick a circuit, or tell me what you want to learn.', { quiet: true, chips: [...(last ? [{ label: `Continue with ${last.c.title}`, run: () => { location.hash = at(last.l, last.c.n, 'measure'); } }] : []), 'Teach me how a diode works', 'How does a power supply work?', 'Explain the transistor'] });
  tutor.perform = async (actions, reply) => {
    const to = actions.find((a) => a.lab);
    return to ? travel(to, actions, reply) : false;
  };
}

// The tutor opens a lab. It answers once the lab is on screen, and a lesson starts right after that.
let landed = null;
async function travel(to, actions, reply) {
  const there = new Promise((ok) => { landed = ok; setTimeout(ok, 5000); });
  location.hash = `#/${to.lab}${to.page ? `/${to.page}` : ''}`;
  await there;
  const rest = actions.filter((a) => a.lab !== to.lab && !a.lesson);
  if (rest.length) await current?.perform(rest);
  if (!actions.some((a) => a.lesson)) return 'moved';
  const here = current;
  if (reply?.say && !(await tutor.say(reply.say, { clip: reply.clips?.say, chips: [] }))) return true; // somebody else is talking now
  if (here && current === here) here.play();
  return true;
}

// ---- moving around

// #/a3/2/measure is lab a3, circuit 2. A circuit also has a short name: #/bjt-bias/study.
function find(hash) {
  const [, first, second, third] = hash.split('/');
  const named = data.labs.flatMap((l) => l.circuits.map((c) => ({ shelf: l, meta: c }))).find((q) => q.meta.key === first && first);
  if (named) return { ...named, mode: second === 'check' ? 'measure' : second || '' };
  const shelf = data.labs.find((l) => l.id === first), meta = shelf?.circuits.find((c) => c.n === Number(second || 1));
  return shelf && meta && !meta.closed ? { shelf, meta, mode: third || '' } : null;
}

function tabs(shelf, meta) {
  if (shelf.circuits.length < 2) return null;
  const nav = el(`<nav class="circuits" aria-label="Circuits of this lab">${shelf.circuits.map((c) => `<a href="${at(shelf, c.n)}" data-n="${c.n}" ${c === meta ? 'aria-current="page"' : ''}><span>${c.n}</span>${esc(c.title)}</a>`).join('')}</nav>`);
  nav.paint = () => shelf.circuits.forEach((c) => nav.querySelector(`[data-n="${c.n}"]`).classList.toggle('done', c.count > 0 && reached(c) >= c.count));
  nav.paint();
  return nav;
}

let trip = 0;
async function route(first) {
  if (!data || who()?.staff) return;
  const go = find(location.hash), mine = ++trip;
  if (!go) {
    const from = current?.meta.id;
    if (from) view.querySelector('.stage')?.style.setProperty('view-transition-name', 'sheet');
    if (!first) await refresh();
    if (mine !== trip) return;
    await (first ? (render) => render() : change)(() => { // the first screen never waits for an animation
      home();
      const c = from && data.labs.flatMap((l) => l.circuits.map((q) => [l, q])).find(([, q]) => q.id === from);
      const node = c && view.querySelector(`[data-lab="${c[0].id}"] [data-n="${c[1].n}"]`);
      if (node) { node.scrollIntoView({ block: 'nearest' }); node.querySelector('canvas')?.style.setProperty('view-transition-name', 'sheet'); }
    });
    return;
  }
  const { shelf, meta, mode } = go;
  if (current?.meta.id === meta.id) { current.go(mode || current.mode); return; }
  let lab;
  try { lab = meta.key ? await call(`tutor/${meta.key}/open`, {}) : await call(`tutor/drawing/${meta.id}`); } catch (e) { notify(e.message); if (first || !current) { history.replaceState(null, '', '#/'); route(true); } return; }
  if (mine !== trip) return;
  view.querySelectorAll('.runs canvas').forEach((c) => { c.style.viewTransitionName = ''; });
  view.querySelector(`[data-lab="${shelf.id}"] [data-n="${meta.n}"] canvas`)?.style.setProperty('view-transition-name', 'sheet');
  const enter = () => {
    current?.leave();
    strips = [];
    header(shelf);
    current = new LabView(lab, { shelf, meta, tutor, name: data.name, game: data.game });
    const nav = tabs(shelf, meta), modes = bar.querySelector('.modes');
    modes.innerHTML = `${current.modes.map(([id, n]) => `<a href="${at(shelf, meta.n, id)}" data-mode="${id}">${n}</a>`).join('')}<i></i>`;
    modes.style.setProperty('--n', current.modes.length);
    current.onProgress = () => nav?.paint();
    current.onMode = (m) => {
      const links = [...modes.querySelectorAll('[data-mode]')], k = links.findIndex((a) => a.dataset.mode === m);
      links.forEach((a, q) => (q === k ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
      modes.style.setProperty('--at', k);
      if (location.hash !== at(shelf, meta.n, m)) history.replaceState(null, '', at(shelf, meta.n, m));
    };
    const key = meta.key;
    tutor.perform = async (actions, reply) => {
      const to = actions.find((a) => a.lab && a.lab !== key);
      if (to) return travel(to, actions, reply);
      return current.perform(actions);
    };
    view.className = 'in-lab';
    view.replaceChildren(...(nav ? [nav] : []), current.node);
    current.stage.style.viewTransitionName = 'sheet';
    current.mount(mode, !!landed);
  };
  if (first) enter(); else await change(enter);
  scrollTo(0, 0);
  landed?.(); landed = null;
}

async function refresh() { data = await call('tutor').catch(() => data); }

addEventListener('hashchange', () => route());
addEventListener('signed-out', () => login('Your session ended. Sign in again.'));
addEventListener('unhandledrejection', (e) => { if (e.reason?.message && e.reason.name !== 'AbortError') notify(e.reason.message); });
start().catch((e) => { signOut(); login(e.message); });

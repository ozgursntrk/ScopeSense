/* ScopeSense · student home, library and workspace navigation (01-library).
   Classic script: shares the existing globals from app.js and mounts 02/03 only
   through the published window.ScopeRC contract. */
(function () {
  'use strict';

  const KEYS = ['rc-lowpass', 'diode-halfwave', 'bjt-bias'];
  const KEY_NUM = { 'rc-lowpass': '01', 'diode-halfwave': '02', 'bjt-bias': '03' };

  const state = {
    navToken: 0,
    view: 'none',
    session: null,
    featured: {},
    heroRevealPlayed: false,
    pending: null,
    homeContext: null,
    otherReturnScrollY: 0,
    workspace: null,
    workspaceSeq: 0,
    transition: null,
    errorRestore: null
  };

  const byId = (id) => document.getElementById(id);

  function text(value) {
    return value == null ? '' : String(value);
  }

  function finiteNonneg(value) {
    const n = Number(value);
    return Number.isFinite(n) && n >= 0 ? n : 0;
  }

  function captureSession() {
    return user && typeof user === 'object'
      ? { ref: user, token: user.token, name: user.name, staff: !!user.staff }
      : null;
  }

  function sessionValid(session) {
    return Boolean(
      session && user && !user.staff && user === session.ref && user.token === session.token
    );
  }

  function motionAllowed() {
    try {
      return !(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (_) {
      return true;
    }
  }

  function syncHiddenMotionClass() {
    try {
      if (!document.body) return;
      document.body.classList.toggle('s1-motion-off', Boolean(document.hidden));
    } catch (_) {
      /* visibility gating is best-effort */
    }
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', syncHiddenMotionClass);
    syncHiddenMotionClass();
  }

  /* ---------- transition orchestration (home <-> workspace, home <-> library) ---------- */

  function finishTransitionNow() {
    const t = state.transition;
    if (!t) return;
    state.transition = null;
    try {
      t.cancel();
    } catch (_) {
      /* the interrupted swap is already finished or cancelled */
    }
  }

  function transitionSwap(swapFn) {
    finishTransitionNow();
    const animate = motionAllowed() && !document.hidden;
    if (!animate) {
      swapFn();
      return;
    }
    if (typeof document.startViewTransition === 'function') {
      let applied = false;
      let cancelled = false;
      let vt = null;
      const run = () => {
        if (applied || cancelled) return;
        applied = true;
        swapFn();
      };
      try {
        vt = document.startViewTransition(run);
      } catch (_) {
        run();
        return;
      }
      const t = {
        cancel() {
          cancelled = true;
          try {
            vt.skipTransition();
          } catch (_) {
            /* ignore unsupported skip */
          }
        }
      };
      state.transition = t;
      const clear = () => {
        if (state.transition === t) state.transition = null;
      };
      if (vt.finished && typeof vt.finished.then === 'function') {
        vt.finished.then(clear, clear);
      } else {
        clear();
      }
      if (vt.ready && typeof vt.ready.catch === 'function') vt.ready.catch(() => {});
      if (vt.updateCallbackDone && typeof vt.updateCallbackDone.catch === 'function') {
        vt.updateCallbackDone.catch(() => {});
      }
      return;
    }
    /* Fallback for browsers without View Transitions: opacity/translate out, swap, in. */
    const main = byId('main');
    const leaving = main ? main.firstElementChild : null;
    let swapped = false;
    let exitAnim = null;
    let enterAnim = null;
    let timer = null;
    const t = {
      cancel() {
        if (timer) clearTimeout(timer);
        if (!swapped) {
          swapped = true;
          try {
            exitAnim && exitAnim.cancel();
          } catch (_) {
            /* ignore */
          }
        } else {
          try {
            enterAnim && enterAnim.cancel();
          } catch (_) {
            /* ignore */
          }
        }
        if (state.transition === t) state.transition = null;
      }
    };
    state.transition = t;
    const apply = () => {
      if (swapped) return;
      swapped = true;
      if (timer) clearTimeout(timer);
      if (exitAnim) {
        try {
          exitAnim.cancel();
        } catch (_) {
          /* ignore */
        }
      }
      swapFn();
      const entering = main ? main.firstElementChild : null;
      if (entering && typeof entering.animate === 'function' && motionAllowed()) {
        try {
          enterAnim = entering.animate(
            [
              { opacity: 0, transform: 'translateY(8px)' },
              { opacity: 1, transform: 'translateY(0)' }
            ],
            { duration: 180, easing: 'cubic-bezier(.2,.7,.22,1)' }
          );
          const clear = () => {
            if (state.transition === t) state.transition = null;
          };
          enterAnim.finished.then(clear, clear);
          return;
        } catch (_) {
          /* fall through to clearing */
        }
      }
      if (state.transition === t) state.transition = null;
    };
    if (!leaving || typeof leaving.animate !== 'function') {
      apply();
      return;
    }
    try {
      exitAnim = leaving.animate(
        [
          { opacity: 1, transform: 'translateY(0)' },
          { opacity: 0, transform: 'translateY(-6px)' }
        ],
        { duration: 110, easing: 'cubic-bezier(.4,0,.6,1)', fill: 'forwards' }
      );
    } catch (_) {
      apply();
      return;
    }
    const done = () => {
      if (!swapped) apply();
    };
    exitAnim.finished.then(done, () => {
      /* cancelled by cancel(): swapped is already true, so nothing is applied */
    });
    timer = setTimeout(done, 140);
  }

  /* ---------- student header and chrome ---------- */

  function brandMarkSvg() {
    return '<svg class="s1-brand-mark" width="34" height="28" viewBox="0 0 36 32" aria-hidden="true" focusable="false"><path d="M1 16h6l5-12 8 24 5-12h10" fill="none" stroke="#e9541e" stroke-width="3.4" stroke-linejoin="round" stroke-linecap="round"/></svg>';
  }

  function arrowSvg(cls) {
    return `<svg class="${cls || 's1-home-arrow'}" width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path d="M4 10h11M11 5l5 5-5 5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  }

  function arrowLeftSvg() {
    return '<svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path d="M16 10H5M9 5l-5 5 5 5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  }

  function searchSvg() {
    return '<svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false"><circle cx="8.5" cy="8.5" r="5.2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M12.4 12.4 16.6 16.6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
  }

  function diodeIcon() {
    return '<svg width="30" height="22" viewBox="0 0 34 24" aria-hidden="true" focusable="false"><path d="M2 12h9M19 12h13M11 4v16M19 4v16M11 4l8 8-8 8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  }

  function bjtIcon() {
    return '<svg width="30" height="24" viewBox="0 0 34 26" aria-hidden="true" focusable="false"><path d="M7 4v18M7 10l11-6v18l-11-6M18 13l10 6M28 19v-6M28 19l3.6-4.6M28 19l-5.8-.8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  }

  function clearChrome() {
    document.body && document.body.classList.remove('s1-student-body');
    const header = byId('header');
    if (header) {
      header.className = '';
      header.innerHTML = '';
    }
  }

  function mountHeader() {
    const header = byId('header');
    if (!header || !user || user.staff) return;
    document.body && document.body.classList.add('s1-student-body');
    header.className = 's1-header';
    header.innerHTML = `<div class="top s1-top"><div class="s1-bar">
      <button type="button" class="brand s1-brand" aria-label="ScopeSense — My labs" onclick="S1Home.goHome()">${brandMarkSvg()}<span>ScopeSense</span></button>
      <div class="s1-account">
        <span class="sub s1-user">${esc(text(user.name) || 'Student')}</span>
        <span class="s1-role">Student</span>
        <button type="button" class="s1-signout" onclick="logout()">Sign out</button>
      </div>
    </div></div>`;
  }

  /* ---------- session / cleanup ---------- */

  function disposeWorkspace() {
    const ws = state.workspace;
    state.workspace = null;
    if (!ws || ws.disposed) return;
    ws.disposed = true;
    const release = ws.release;
    ws.release = null;
    ws.session = null;
    if (typeof release === 'function') {
      try {
        release();
      } catch (_) {
        /* release is best-effort; navigation must still proceed */
      }
    }
  }

  function reset() {
    finishTransitionNow();
    state.navToken++;
    clearPending(true);
    disposeWorkspace();
    state.view = 'none';
    state.session = null;
    state.featured = {};
    state.homeContext = null;
    state.otherReturnScrollY = 0;
    state.heroRevealPlayed = false;
    state.errorRestore = null;
    const main = byId('main');
    if (main) {
      main.classList.remove('s1-main', 's1-returning');
      main.removeAttribute('aria-busy');
      main.removeAttribute('tabindex');
      main.inert = false;
    }
    clearChrome();
  }

  function prepareLegacyRoute() {
    finishTransitionNow();
    state.navToken++;
    clearPending(true);
    disposeWorkspace();
    state.view = 'legacy';
    state.homeContext = null;
    state.errorRestore = null;
    const main = byId('main');
    if (main) {
      main.classList.remove('s1-main', 's1-returning');
      main.removeAttribute('aria-busy');
      main.removeAttribute('tabindex');
      main.inert = false;
    }
  }

  /* ---------- data selection ---------- */

  function selectFeatured(list) {
    const out = {};
    if (!Array.isArray(list)) return out;
    for (const key of KEYS) {
      let best = null;
      for (const item of list) {
        if (!item || typeof item !== 'object') continue;
        if (item.showcase_key !== key) continue;
        if (item.kind !== 'experiment') continue;
        if (item.published !== true) continue;
        if (item.archived) continue;
        const id = Number(item.id);
        if (!Number.isInteger(id) || id <= 0) continue;
        if (!best || id < Number(best.id)) best = item;
      }
      if (best) out[key] = best;
    }
    return out;
  }

  function progressLine(item, withPractice) {
    const count = finiteNonneg(item.count);
    const done = Math.min(finiteNonneg(item.done), count || finiteNonneg(item.done));
    const exam = item.mode === 'exam';
    if (item.submitted_at) return count ? `Submitted · ${done} of ${count} measurements` : 'Submitted';
    if (exam) return count ? `Exam mode · ${count} ${count === 1 ? 'measurement' : 'measurements'}` : 'Exam mode';
    const prefix = withPractice ? 'Practice · ' : '';
    if (count && done > 0) return `${prefix}${done} of ${count} measurements recorded`;
    if (count) return `${prefix}${count} ${count === 1 ? 'measurement' : 'measurements'}`;
    return withPractice ? 'Practice' : '';
  }

  /* ---------- calibrated RC scope preview (real item.mini data only) ---------- */

  function niceStep(raw) {
    const x = Math.abs(Number(raw));
    if (!Number.isFinite(x) || x === 0) return 1;
    const exp = Math.floor(Math.log10(x));
    const base = Math.pow(10, exp);
    const f = x / base;
    const nice = f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10;
    return nice * base;
  }

  function axisNumber(value, step) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '0';
    if (n === 0) return '0';
    if (Math.abs(n) >= 10) return n.toFixed(0);
    if (Math.abs(n) >= 1) return step >= 1 ? n.toFixed(1) : n.toFixed(2);
    return n.toFixed(2);
  }

  function frequencyLabel(value) {
    const f = Number(value);
    if (!Number.isFinite(f) || f <= 0) return '';
    if (f >= 1000) return `${Number((f / 1000).toPrecision(3))} kHz`;
    return `${Number(f.toPrecision(3))} Hz`;
  }

  function validMiniPoints(raw) {
    if (!Array.isArray(raw)) return [];
    const pts = [];
    for (const pair of raw) {
      if (!Array.isArray(pair) || pair.length < 2) continue;
      const t = Number(pair[0]);
      const v = Number(pair[1]);
      if (!Number.isFinite(t) || !Number.isFinite(v)) continue;
      pts.push([t, v]);
    }
    pts.sort((a, b) => a[0] - b[0]);
    return pts;
  }

  function emptyScopeHtml(message, title) {
    return `<div class="s1-preview" role="img" aria-label="${esc(message)}">
      <div class="s1-preview-bar"><span class="s1-preview-title">${esc(title || 'Scope preview')}</span></div>
      <div class="s1-preview-empty"><span>${esc(message)}</span></div>
    </div>`;
  }

  function scopePreviewHtml(item, reveal) {
    const pts = validMiniPoints(item.mini);
    if (pts.length < 2) {
      const msg = item.mode === 'exam' ? 'Reference hidden in exam mode' : 'Preview unavailable';
      return emptyScopeHtml(msg);
    }
    const W = 600;
    const H = 200;
    let tMin = pts[0][0];
    let tMax = pts[pts.length - 1][0];
    if (!(tMax > tMin)) return emptyScopeHtml('Preview unavailable');
    const freqValue = Number(item.frequency);
    const hasDriveFrequency = Number.isFinite(freqValue) && freqValue > 0;
    // The seeded RC invitation drives C1 with a 2 Vpp (1 V peak) zero-offset
    // sine at item.frequency. Draw that calibrated source alongside the real
    // simulated OUT samples (item.mini) on the same time grid.
    const drivePts = hasDriveFrequency
      ? pts.map((p) => [p[0], Math.sin(2 * Math.PI * freqValue * p[0])])
      : [];
    let vMin = Infinity;
    let vMax = -Infinity;
    for (const p of pts.concat(drivePts)) {
      if (p[1] < vMin) vMin = p[1];
      if (p[1] > vMax) vMax = p[1];
    }
    if (vMin === vMax) {
      vMin -= 1;
      vMax += 1;
    }
    let vLo;
    let vHi;
    if (vMin <= 0 && vMax >= 0) {
      const maxAbs = Math.max(Math.abs(vMin), Math.abs(vMax));
      const step = niceStep(maxAbs / 2);
      const lim = Math.ceil(maxAbs / step - 1e-9) * step;
      const safeLim = lim > 0 ? lim : niceStep(maxAbs || 1);
      vLo = -safeLim;
      vHi = safeLim;
    } else {
      const step = niceStep((vMax - vMin) / 2);
      vLo = Math.floor(vMin / step) * step;
      vHi = Math.ceil(vMax / step) * step;
    }
    if (!(vHi > vLo)) return emptyScopeHtml('Preview unavailable');

    const tMinMs = tMin * 1000;
    const tMaxMs = tMax * 1000;
    const stepMs = niceStep((tMaxMs - tMinMs) / 4);
    const startMs = Math.floor(tMinMs / stepMs + 1e-9) * stepMs;
    let endMs = Math.ceil(tMaxMs / stepMs - 1e-9) * stepMs;
    if (!(endMs > startMs)) endMs = startMs + stepMs;
    let tickCount = Math.round((endMs - startMs) / stepMs);
    while (tickCount > 7) {
      endMs = startMs + stepMs * Math.ceil(tickCount / 2);
      tickCount = Math.round((endMs - startMs) / stepMs);
      break;
    }
    const tickStep = tickCount > 0 ? (endMs - startMs) / tickCount : stepMs;
    const xTicks = [];
    for (let i = 0; i <= Math.min(tickCount, 7); i++) xTicks.push(startMs + i * (endMs - startMs) / Math.max(1, tickCount));

    const xFor = (t) => ((t * 1000 - startMs) / (endMs - startMs)) * W;
    const yFor = (v) => H - ((v - vLo) / (vHi - vLo)) * H;

    const grid = [];
    for (let i = 1; i < 12; i++) {
      const x = (i / 12) * W;
      grid.push(`<line x1="${x.toFixed(2)}" y1="0" x2="${x.toFixed(2)}" y2="${H}" />`);
    }
    for (let i = 1; i < 8; i++) {
      const y = (i / 8) * H;
      grid.push(`<line x1="0" y1="${y.toFixed(2)}" x2="${W}" y2="${y.toFixed(2)}" />`);
    }
    let zeroLine = '';
    if (vLo <= 0 && vHi >= 0) {
      const y0 = yFor(0);
      zeroLine = `<line class="s1-preview-zero" x1="0" y1="${y0.toFixed(2)}" x2="${W}" y2="${y0.toFixed(2)}" />`;
    }
    let d = '';
    for (let i = 0; i < pts.length; i++) {
      const x = xFor(pts[i][0]);
      const y = yFor(pts[i][1]);
      d += `${i ? 'L' : 'M'}${x.toFixed(2)} ${y.toFixed(2)}`;
    }
    let dDrive = '';
    for (let i = 0; i < drivePts.length; i++) {
      const x = xFor(drivePts[i][0]);
      const y = yFor(drivePts[i][1]);
      dDrive += `${i ? 'L' : 'M'}${x.toFixed(2)} ${y.toFixed(2)}`;
    }
    const stepLabel = tickStep;
    const xLabels = xTicks
      .map((v, i) => `<span>${i === xTicks.length - 1 ? esc(`${axisNumber(v, stepLabel)} ms`) : esc(axisNumber(v, stepLabel))}</span>`)
      .join('');
    const yMid = (vHi + vLo) / 2;
    const yLabels = `<span>${esc(`${axisNumber(vHi, 1)} V`)}</span><span>${esc(axisNumber(yMid, 1))}</span><span>${esc(`${axisNumber(vLo, 1)} V`)}</span>`;
    const freq = frequencyLabel(item.frequency);
    const drivePath = dDrive ? `<path class="s1-preview-trace-in" d="${dDrive}" />` : '';
    const label = `Simulated ${dDrive ? 'input and ' : ''}output waveforms${dDrive ? ' of the RC low-pass' : ' across the capacitor'}${freq ? ` at ${freq}` : ''}: ${pts.length} samples from ${axisNumber(startMs, stepMs)} to ${axisNumber(endMs, stepMs)} milliseconds.`;
    const driveLegend = dDrive ? `<span class="s1-preview-legend-item s1-preview-legend-in"><span class="s1-legend-line s1-legend-line--in" aria-hidden="true"></span>IN</span>` : '';
    return `<div class="s1-preview">
      <div class="s1-preview-bar">
        <span class="s1-preview-title">Simulated output${freq ? `<span class="s1-preview-meta"> · ${esc(freq)} · ${pts.length} samples</span>` : `<span class="s1-preview-meta"> · ${pts.length} samples</span>`}</span>
        <span class="s1-preview-legend">${driveLegend}<span class="s1-preview-legend-item s1-preview-legend-out"><span class="s1-legend-line" aria-hidden="true"></span>OUT</span></span>
      </div>
      <div class="s1-preview-body">
        <div class="s1-preview-y" aria-hidden="true">${yLabels}</div>
        <div class="s1-preview-plot">
          <svg class="s1-preview-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(label)}" focusable="false">
            <g class="s1-preview-grid">${grid.join('')}</g>
            ${zeroLine}
            <g class="s1-preview-trace${reveal ? ' s1-preview-trace--reveal' : ''}"><path class="s1-preview-trace-out" d="${d}" />${drivePath}</g>
          </svg>
        </div>
      </div>
      <div class="s1-preview-x" aria-hidden="true">${xLabels}</div>
    </div>`;
  }

  /* ---------- home markup ---------- */

  function heroHtml(item, reveal) {
    const title = text(item.title) || 'Untitled lab';
    const summary = text(item.summary);
    const exam = item.mode === 'exam';
    const submitted = Boolean(item.submitted_at);
    const done = finiteNonneg(item.done);
    const cta = submitted ? 'Review in lab bench' : done > 0 ? 'Resume experiment' : 'Open experiment';
    const meta = progressLine(item, false);
    return `<article class="s1-hero${reveal ? ' s1-hero--reveal' : ''}" data-s1="rc-invitation" aria-labelledby="s1-hero-title">
      <div class="s1-hero-copy">
        <div class="s1-hero-eyebrow"><span class="s1-hero-num">01</span><span class="s1-hero-slash" aria-hidden="true">/</span><span>${exam ? 'Exam mode' : 'Practice'}</span></div>
        <h2 id="s1-hero-title">${esc(title)}</h2>
        ${summary ? `<p class="s1-hero-summary">${esc(summary)}</p>` : ''}
        ${meta ? `<p class="s1-hero-meta">${esc(meta)}</p>` : ''}
        <button type="button" class="s1-hero-cta" data-open-lab="rc-lowpass" onclick="S1Home.openFeatured('rc-lowpass', this)"><span data-s1-cta-label>${esc(cta)}</span>${arrowSvg()}</button>
      </div>
      <div class="s1-hero-scope">${scopePreviewHtml(item, reveal)}</div>
    </article>`;
  }

  function emptyHeroHtml(options) {
    return `<article class="s1-hero s1-hero--empty" data-s1="hero-empty" data-empty-reason="${esc(options.reason || 'unavailable')}" aria-labelledby="s1-hero-title">
      <div class="s1-hero-copy">
        <div class="s1-hero-eyebrow"><span class="s1-hero-num">01</span><span class="s1-hero-slash" aria-hidden="true">/</span><span>${esc(options.eyebrowRight || 'Practice')}</span></div>
        <h2 id="s1-hero-title">${esc(options.title)}</h2>
        <p class="s1-hero-summary">${esc(options.body)}</p>
        <button type="button" class="s1-hero-cta" data-s1="empty-hero-action" onclick="${options.action}"><span>${esc(options.actionLabel)}</span>${arrowSvg()}</button>
      </div>
      <div class="s1-hero-scope">${emptyScopeHtml(options.scopeMsg || 'Preview unavailable', options.scopeTitle || 'Scope preview')}</div>
    </article>`;
  }

  function companionRowHtml(item) {
    const key = item.showcase_key;
    const title = text(item.title) || 'Untitled lab';
    const course = text(item.course);
    const status = progressLine(item, true);
    const sub = [course, status].filter(Boolean).join(' · ');
    const num = KEY_NUM[key] || '';
    const icon = key === 'diode-halfwave' ? diodeIcon() : bjtIcon();
    const aria = `Open ${title}${sub ? ` — ${sub}` : ''}`;
    return `<button type="button" class="s1-row" data-open-lab="${esc(key)}" aria-label="${esc(aria)}" onclick="S1Home.openFeatured('${esc(key)}', this)">
      <span class="s1-row-num" aria-hidden="true">${esc(num)}</span>
      <span class="s1-row-icon" aria-hidden="true">${icon}</span>
      <span class="s1-row-main"><span class="s1-row-title">${esc(title)}</span><span class="s1-row-sub">${esc(sub)}</span></span>
      <span class="s1-row-side" aria-hidden="true">${arrowSvg('s1-home-arrow s1-row-arrow')}</span>
    </button>`;
  }

  function otherBarHtml() {
    const list = Array.isArray(items) ? items : [];
    const total = list.length;
    const countLabel = total === 0 ? 'No labs in the library' : `${total} ${total === 1 ? 'lab' : 'labs'} in the full library`;
    const activeAssignments = list.filter((o) => o && typeof o === 'object' && o.kind === 'assignment' && !o.archived);
    let shortcut = '';
    if (activeAssignments.length) {
      const examCount = activeAssignments.filter((o) => o.mode === 'exam').length;
      const single = activeAssignments.length === 1;
      const first = activeAssignments[0];
      const firstTitle = text(first.title) || 'Assigned lab';
      let label;
      let sub;
      if (single) {
        label = examCount > 0 ? 'Assigned exam' : 'Assigned lab';
        sub = firstTitle;
      } else {
        label = examCount > 0
          ? `${activeAssignments.length} assignments · ${examCount} exam${examCount === 1 ? '' : 's'}`
          : `${activeAssignments.length} assignments`;
        sub = firstTitle;
      }
      const aria = single ? `${label}: ${firstTitle}` : `${label}. Open assignments`;
      shortcut = `<button type="button" class="s1-assignbtn" data-s1="assignments-shortcut" aria-label="${esc(aria)}" onclick="S1Home.openAssignments(this)"><span class="s1-assignbtn-main">${esc(label)}</span>${sub ? `<span class="s1-assignbtn-sub">${esc(sub)}</span>` : ''}${arrowSvg('s1-home-arrow s1-assignbtn-arrow')}</button>`;
    }
    return `<div class="s1-otherbar">
      <button type="button" class="s1-otherbtn" data-s1="other-labs" aria-controls="s1-other-view" aria-expanded="false" onclick="S1Home.openOther(this)"><span class="s1-otherbtn-main">Other labs</span><span class="s1-otherbtn-meta">${esc(countLabel)}</span>${arrowSvg('s1-home-arrow s1-otherbtn-arrow')}</button>
      ${shortcut}
    </div>`;
  }

  function miniTraceSvg(item, locked) {
    const message = locked || item.mode === 'exam' ? 'Reference hidden' : 'Preview unavailable';
    const pts = validMiniPoints(item.mini);
    if (locked || pts.length < 2) return `<div class="s1-lib-mini-empty">${esc(message)}</div>`;
    let tMin = pts[0][0];
    let tMax = pts[pts.length - 1][0];
    if (!(tMax > tMin)) return `<div class="s1-lib-mini-empty">${esc(message)}</div>`;
    let vMin = Infinity;
    let vMax = -Infinity;
    for (const p of pts) {
      if (p[1] < vMin) vMin = p[1];
      if (p[1] > vMax) vMax = p[1];
    }
    if (vMin === vMax) {
      vMin -= 1;
      vMax += 1;
    }
    const pad = (vMax - vMin) * 0.1;
    vMin -= pad;
    vMax += pad;
    let d = '';
    for (let i = 0; i < pts.length; i++) {
      const x = ((pts[i][0] - tMin) / (tMax - tMin)) * 240;
      const y = 64 - ((pts[i][1] - vMin) / (vMax - vMin)) * 64;
      d += `${i ? 'L' : 'M'}${x.toFixed(2)} ${y.toFixed(2)}`;
    }
    return `<svg class="s1-lib-mini" viewBox="0 0 240 64" preserveAspectRatio="none" aria-hidden="true" focusable="false"><line x1="0" y1="32" x2="240" y2="32" stroke="#303338" stroke-width="1" vector-effect="non-scaling-stroke"/><path d="${d}" fill="none" stroke="#ff7847" stroke-width="1.8" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
  }

  function studentLibraryCardHtml(o, i) {
    const isGroup = o.kind === 'assignment';
    const id = Number(o.id);
    const safeId = Number.isInteger(id) && id > 0 ? id : 0;
    const done = finiteNonneg(o.done);
    const count = finiteNonneg(o.count);
    const pct = count ? Math.round(100 * Math.min(done, count) / count) : 0;
    const locked = typeof isExpectedHidden === 'function' && isExpectedHidden(o);
    const status = o.submitted_at ? 'Submitted' : (count && done >= count) ? 'Complete' : done ? 'In progress' : 'Ready';
    const badge = o.mode === 'exam' ? (typeof modeBadge === 'function' ? modeBadge(o) : '<span class="pill">Exam mode</span>') : '';
    const handler = isGroup ? `S1Home.openLegacyAssignment(${safeId})` : `openLab(${safeId})`;
    const action = done ? 'Resume lab' : 'Open lab';
    const meta = isGroup
      ? `${done}/${count} measurements · ${finiteNonneg(o.done_sections)}/${finiteNonneg(o.section_count)} sections`
      : `${done} / ${count} measurements`;
    const course = text(o.course) || (isGroup ? 'Assigned lab' : `Lab ${String(Number(i) + 1).padStart(2, '0')}`);
    return `<section class="card experiment s1-lib-card" data-idx="${Number(i)}">
      <div class="spread"><div class="tag">${esc(course)}${isGroup ? ` · ${esc(text(o.section_count ?? 0))} ${Number(o.section_count) === 1 ? 'section' : 'sections'}` : ''}</div><div class="row s1-lib-card-badges">${badge}<span class="pill">${status}</span></div></div>
      <div class="miniwrap">${miniTraceSvg(o, locked)}</div>
      <h2>${esc(text(o.title) || 'Untitled lab')}</h2>
      <p>${esc(text(o.summary))}</p>
      <div class="s1-lib-card-progress"><small>${esc(meta)}${o.fault ? ` · ${esc(o.fault)}` : ''}</small><div class="stripe"><div style="width:${pct}%"></div></div></div>
      <button type="button" onclick="${handler}">${action} →</button>
    </section>`;
  }

  function filterOptionsHtml() {
    return '<option value="">All courses</option><option value="İYTE">İYTE EE315</option><option value="MIT">MIT</option><option value="UC Berkeley">UC Berkeley</option><option value="CU Boulder">CU Boulder</option><option value="Kansas">Kansas</option><option value="_">Other labs</option>';
  }

  function otherLabsHtml() {
    const list = Array.isArray(items) ? items : [];
    const indexed = list.map((o, i) => ({ o, i })).filter(({ o }) => o && typeof o === 'object');
    const assigned = indexed.filter(({ o }) => o.kind === 'assignment' && !o.archived);
    const archived = indexed.filter(({ o }) => Boolean(o.archived));
    const labs = indexed.filter(({ o }) => o.kind !== 'assignment' && !o.archived);
    const groupHtml = (name, title, note, entries) => {
      if (!entries.length) return '';
      return `<section class="s1-lib-group" data-s1-group="${name}" tabindex="-1" aria-labelledby="s1-group-${name}">
        <div class="s1-lib-group-head"><h2 id="s1-group-${name}">${esc(title)}</h2><small>${esc(note)}</small></div>
        <div class="grid gap">${entries.map(({ o, i }) => studentLibraryCardHtml(o, i)).join('')}</div>
      </section>`;
    };
    const groups = [
      groupHtml('assignments', 'Assigned to you', `${assigned.length} assigned`, assigned),
      groupHtml('labs', 'Published labs', `${labs.length} ${labs.length === 1 ? 'lab' : 'labs'}`, labs),
      groupHtml('archived', 'Archived', `${archived.length} archived`, archived)
    ].join('');
    const counts = [`${list.length} ${list.length === 1 ? 'lab' : 'labs'} available`];
    if (assigned.length) counts.push(`${assigned.length} assigned`);
    if (archived.length) counts.push(`${archived.length} archived`);
    const emptyAll = !groups
      ? '<p class="s1-lib-empty s1-lib-empty--visible">No labs are available for this account yet.</p>'
      : '';
    return `<section class="s1-other" id="s1-other-view" data-s1="other-labs-view" aria-labelledby="s1-other-title" hidden>
      <div class="s1-other-head">
        <button type="button" class="s1-other-back" onclick="S1Home.closeOther()">${arrowLeftSvg()}<span>My labs</span></button>
        <div class="s1-home-kicker"><span class="s1-home-kicker-mark" aria-hidden="true"></span>Library</div>
        <h1 id="s1-other-title" tabindex="-1">Other labs</h1>
        <p class="s1-home-lede">Every published and assigned lab available to your account, including submitted and archived work. <span class="s1-other-counts">${esc(counts.join(' · '))}</span></p>
      </div>
      <div class="s1-lib-filters" role="search">
        <label class="s1-lib-search" for="findLab"><span class="s1-home-sr">Search labs</span>${searchSvg()}<input id="findLab" type="search" placeholder="Search labs, courses, or topics" aria-label="Filter experiments" autocomplete="off" oninput="filterLibrary()"></label>
        <select id="labGroup" aria-label="Course" onchange="filterLibrary()">${filterOptionsHtml()}</select>
        <small id="showing" aria-live="polite">${list.length} of ${list.length} experiments</small>
        <button type="button" class="s1-lib-ghost" onclick="S1Home.openValidation()">Validation results</button>
      </div>
      ${groups}
      ${emptyAll}
      <p id="s1-no-results" class="s1-lib-empty" hidden>No labs match your search.</p>
    </section>`;
  }

  function homeHtml(featured, options) {
    const rc = featured['rc-lowpass'];
    const companions = KEYS.slice(1).map((k) => featured[k]).filter(Boolean);
    const list = Array.isArray(items) ? items : [];
    let hero;
    if (rc) {
      hero = heroHtml(rc, Boolean(options && options.reveal));
    } else if (!list.length) {
      hero = emptyHeroHtml({
        reason: 'empty',
        eyebrowRight: 'Library',
        title: 'No labs are available yet',
        body: 'Nothing is published or assigned to this account right now. Check again in a moment.',
        actionLabel: 'Check again',
        action: 'S1Home.showHome()',
        scopeMsg: 'No lab data available',
        scopeTitle: 'Scope preview'
      });
    } else if (companions.length) {
      hero = emptyHeroHtml({
        reason: 'rc-unavailable',
        eyebrowRight: 'Practice',
        title: 'RC low-pass filter is unavailable',
        body: 'This featured workspace is not published for your account right now. Your other labs remain available.',
        actionLabel: 'Browse other labs',
        action: 'S1Home.openOther(this)',
        scopeMsg: 'Preview unavailable',
        scopeTitle: 'RC scope preview'
      });
    } else {
      hero = emptyHeroHtml({
        reason: 'no-featured',
        eyebrowRight: 'Featured',
        title: 'No featured labs right now',
        body: 'Nothing is featured for this account at the moment. Every published and assigned lab is still in Other labs.',
        actionLabel: 'Open other labs',
        action: 'S1Home.openOther(this)',
        scopeMsg: 'No featured preview',
        scopeTitle: 'Scope preview'
      });
    }
    const lede = rc
      ? 'Start with the RC low-pass filter, then continue with a school lab. Other labs and assignments stay in one place.'
      : 'Open your available labs below, or browse the full library when you need another experiment, assignment, or past work.';
    const rows = companions.length
      ? `<div class="s1-rows" role="group" aria-label="School labs">${companions.map(companionRowHtml).join('')}</div>`
      : '';
    return `<div class="s1-home">
      <div class="s1-home-main" data-s1="home">
        <header class="s1-home-head">
          <div class="s1-home-kicker"><span class="s1-home-kicker-mark" aria-hidden="true"></span>EE 471 · Analog electronics</div>
          <h1 id="s1-home-title" tabindex="-1">My labs</h1>
          <p class="s1-home-lede">${esc(lede)}</p>
        </header>
        ${hero}
        ${rows}
        ${otherBarHtml()}
        <footer class="s1-home-foot"><span>EE 471 · Analog electronics</span><span>Local workspace · Practice is ungraded</span></footer>
      </div>
      ${otherLabsHtml()}
    </div>`;
  }

  function loadingHomeHtml(message) {
    return `<div class="s1-home"><section class="s1-home-state s1-home-state--loading" role="status" aria-live="polite" aria-busy="true"><div class="s1-home-kicker"><span class="s1-home-kicker-mark" aria-hidden="true"></span>EE 471 · Analog electronics</div><p class="s1-home-loading-text">${esc(message || 'Loading your labs…')}</p></section></div>`;
  }

  function renderErrorState(message) {
    const main = byId('main');
    state.view = 'error';
    if (main) {
      main.inert = false;
      main.classList.add('s1-main');
      main.classList.remove('s1-returning');
      main.removeAttribute('aria-busy');
      main.removeAttribute('tabindex');
      main.innerHTML = `<div class="s1-home"><section class="s1-home-state s1-home-state--error" role="alert">
        <div class="s1-home-kicker"><span class="s1-home-kicker-mark" aria-hidden="true"></span>EE 471 · Analog electronics</div>
        <h1 id="s1-error-title" tabindex="-1">Could not load your labs</h1>
        <p class="s1-home-lede">${esc(message || 'The lab library could not be loaded. Please try again.')}</p>
        <div class="s1-home-state-actions"><button type="button" class="s1-hero-cta" data-s1="retry" onclick="S1Home.retryHome()"><span>Try again</span>${arrowSvg()}</button></div>
      </section></div>`;
    }
    window.scrollTo(0, 0);
    const title = byId('s1-error-title');
    try {
      title && title.focus({ preventScroll: true });
    } catch (_) {
      /* ignore focus edge */
    }
  }

  /* ---------- loading, home refresh and return ---------- */

  async function fetchAndRenderHome(token, session, options) {
    let response;
    try {
      response = await api('labs');
    } catch (error) {
      if (!user) {
        if (typeof toast === 'function' && error && error.message) toast(error.message);
        return;
      }
      if (token !== state.navToken || !sessionValid(session)) return;
      state.errorRestore = options.restore || null;
      renderErrorState(error && error.message ? error.message : 'The lab library could not be loaded. Please try again.');
      return;
    }
    if (token !== state.navToken || !sessionValid(session)) return;
    const main = byId('main');
    if (!main) return;
    items = Array.isArray(response && response.items) ? response.items : [];
    azure = Boolean(response && response.azure);
    lab = null;
    currentAssignment = null;
    clearTransientState();
    const featured = selectFeatured(items);
    state.featured = featured;
    const reveal = !state.heroRevealPlayed && !document.hidden && motionAllowed();
    state.heroRevealPlayed = true;
    const restore = options.restore || null;
    const apply = () => {
      const targetMain = byId('main');
      if (!targetMain) return;
      targetMain.inert = false;
      targetMain.classList.add('s1-main');
      targetMain.classList.remove('s1-returning');
      targetMain.removeAttribute('aria-busy');
      targetMain.removeAttribute('tabindex');
      targetMain.innerHTML = homeHtml(featured, { reveal });
      state.view = 'home';
      state.pending = null;
      state.session = session;
      if (restore) {
        const target = Array.from(targetMain.querySelectorAll('[data-open-lab]')).find((el) => el.dataset.openLab === restore.focusKey);
        const y = Number.isFinite(Number(restore.scrollY)) ? Math.max(0, Number(restore.scrollY)) : 0;
        window.scrollTo(0, y);
        const focusEl = target || targetMain.querySelector('#s1-home-title');
        try {
          focusEl && focusEl.focus({ preventScroll: true });
        } catch (_) {
          try {
            focusEl && focusEl.focus();
          } catch (__) {
            /* ignore */
          }
        }
        window.scrollTo(0, y);
      } else {
        window.scrollTo(0, 0);
        const title = targetMain.querySelector('#s1-home-title');
        try {
          title && title.focus({ preventScroll: true });
        } catch (_) {
          /* ignore */
        }
      }
    };
    if (restore) transitionSwap(apply);
    else apply();
  }

  function showHome(options) {
    if (!user || user.staff) return;
    finishTransitionNow();
    state.navToken++;
    const token = state.navToken;
    clearPending(true);
    disposeWorkspace();
    mountHeader();
    const session = captureSession();
    if (!sessionValid(session)) return;
    state.session = session;
    state.view = 'loading';
    state.homeContext = null;
    state.errorRestore = options && options.restore ? options.restore : null;
    const main = byId('main');
    if (!main) return;
    main.inert = false;
    main.classList.add('s1-main');
    main.classList.remove('s1-returning');
    main.removeAttribute('aria-busy');
    main.removeAttribute('tabindex');
    main.innerHTML = loadingHomeHtml('Loading your labs…');
    window.scrollTo(0, 0);
    return fetchAndRenderHome(token, session, { restore: state.errorRestore });
  }

  function retryHome() {
    return showHome({ restore: state.errorRestore });
  }

  function returnHome() {
    const ws = state.workspace;
    if (!ws || state.view !== 'workspace') return;
    finishTransitionNow();
    const token = ++state.navToken;
    const session = ws.session || captureSession();
    const context = state.homeContext || { scrollY: 0, focusKey: 'rc-lowpass' };
    clearPending(true);
    state.view = 'returning';
    disposeWorkspace();
    const main = byId('main');
    if (main) {
      main.removeAttribute('tabindex');
      main.setAttribute('aria-busy', 'true');
      main.classList.add('s1-returning');
      main.classList.add('s1-main');
      main.inert = true;
      if (!main.firstElementChild) main.innerHTML = loadingHomeHtml('Returning to your labs…');
    }
    return fetchAndRenderHome(token, session, { restore: context });
  }

  /* ---------- other labs view ---------- */

  function openOther(trigger, focusAssignments) {
    if (!user || user.staff) return;
    const main = byId('main');
    if (!main) return;
    const homeEl = main.querySelector('[data-s1="home"]');
    const otherEl = main.querySelector('[data-s1="other-labs-view"]');
    if (!homeEl || !otherEl) return;
    if (state.view === 'other' && !otherEl.hidden) {
      otherEl.querySelector('#s1-other-title')?.focus?.();
      return;
    }
    finishTransitionNow();
    clearPending(true);
    disposeWorkspace();
    const token = ++state.navToken;
    state.otherReturnScrollY = window.scrollY;
    state.view = 'other';
    transitionSwap(() => {
      if (token !== state.navToken) return;
      homeEl.hidden = true;
      otherEl.hidden = false;
      state.view = 'other';
      const triggerBtn = homeEl.querySelector('[data-s1="other-labs"]');
      if (triggerBtn) triggerBtn.setAttribute('aria-expanded', 'true');
      const group = focusAssignments ? otherEl.querySelector('[data-s1-group="assignments"]') : null;
      const title = otherEl.querySelector('#s1-other-title');
      window.scrollTo(0, 0);
      if (group) {
        const y = group.getBoundingClientRect().top + window.scrollY - 20;
        window.scrollTo(0, Math.max(0, y));
        try {
          group.focus({ preventScroll: true });
        } catch (_) {
          /* ignore */
        }
        window.scrollTo(0, Math.max(0, y));
      } else if (title) {
        try {
          title.focus({ preventScroll: true });
        } catch (_) {
          /* ignore */
        }
        window.scrollTo(0, 0);
      }
    });
  }

  function openAssignments(trigger) {
    return openOther(trigger, true);
  }

  function closeOther() {
    if (state.view !== 'other') return;
    const main = byId('main');
    if (!main) return;
    const homeEl = main.querySelector('[data-s1="home"]');
    const otherEl = main.querySelector('[data-s1="other-labs-view"]');
    if (!homeEl || !otherEl) return;
    finishTransitionNow();
    const token = ++state.navToken;
    transitionSwap(() => {
      if (token !== state.navToken) return;
      otherEl.hidden = true;
      homeEl.hidden = false;
      state.view = 'home';
      const triggerBtn = homeEl.querySelector('[data-s1="other-labs"]');
      if (triggerBtn) triggerBtn.setAttribute('aria-expanded', 'false');
      const y = Number.isFinite(state.otherReturnScrollY) ? Math.max(0, state.otherReturnScrollY) : 0;
      window.scrollTo(0, y);
      try {
        triggerBtn && triggerBtn.focus({ preventScroll: true });
      } catch (_) {
        /* ignore */
      }
      window.scrollTo(0, y);
    });
  }

  /* ---------- featured navigation and 02 contract ---------- */

  function clearPending(restoreButton) {
    const pending = state.pending;
    state.pending = null;
    if (!pending || !pending.button) return;
    const button = pending.button;
    try {
      button.classList.remove('s1-home-busy');
      button.removeAttribute('aria-busy');
      if (pending.labelEl && pending.oldLabel != null) pending.labelEl.textContent = pending.oldLabel;
    } catch (_) {
      /* button may have been removed by a rerender */
    }
  }

  function openFeatured(key, trigger) {
    if (!user || user.staff || !KEYS.includes(key)) return;
    const main = byId('main');
    if (!main) return;
    if (state.pending && state.pending.key === key) return;
    if (state.view === 'other' || state.view === 'returning' || state.view === 'loading' || state.view === 'error') return;
    if (!main.querySelector('[data-s1="home"]')) return;
    finishTransitionNow();
    const token = ++state.navToken;
    clearPending(true);
    const featured = selectFeatured(items);
    state.featured = featured;
    const item = featured[key];
    if (!item) return;
    const id = Number(item.id);
    if (!Number.isInteger(id) || id <= 0) return;
    const session = captureSession();
    if (!sessionValid(session)) return;

    const moduleReady = Boolean(window.ScopeRC && typeof window.ScopeRC.mount === 'function');
    if (key !== 'rc-lowpass' || !moduleReady) {
      state.homeContext = null;
      state.view = 'legacy';
      return openLab(id, 0);
    }

    state.view = 'home';
    state.homeContext = { scrollY: window.scrollY, focusKey: key };
    state.pending = { key, id, token, button: trigger || null, labelEl: null, oldLabel: null };
    if (trigger) {
      if (motionAllowed() && !document.hidden) trigger.classList.add('s1-home-busy');
      trigger.setAttribute('aria-busy', 'true');
      const labelEl = trigger.querySelector('[data-s1-cta-label]');
      if (labelEl) {
        state.pending.labelEl = labelEl;
        state.pending.oldLabel = labelEl.textContent;
        labelEl.textContent = 'Opening…';
      }
    }
    (async () => {
      let detail;
      try {
        detail = await api('labs/' + id);
      } catch (error) {
        if (state.pending && state.pending.token === token) clearPending(true);
        if (!user) {
          if (typeof toast === 'function' && error && error.message) toast(error.message);
          return;
        }
        if (token !== state.navToken) return;
        if (!sessionValid(session)) return;
        if (typeof toast === 'function') toast((error && error.message) || 'Could not open this experiment.');
        return;
      }
      if (token !== state.navToken || !state.pending || state.pending.token !== token) return;
      if (!sessionValid(session)) {
        clearPending(true);
        return;
      }
      const currentMain = byId('main');
      if (!currentMain || state.view === 'other' || !currentMain.querySelector('[data-s1="home"]')) {
        if (state.pending && state.pending.token === token) clearPending(true);
        return;
      }
      state.pending = null;
      const canMount = Boolean(
        detail && typeof detail === 'object'
        && Number(detail.id) === id
        && detail.showcase_key === 'rc-lowpass'
        && detail.kind === 'experiment'
        && detail.mode === 'practice'
        && detail.published === true
        && !detail.archived
        && !detail.submitted_at
        && window.ScopeRC && typeof window.ScopeRC.mount === 'function'
      );
      if (!canMount) {
        if (trigger) {
          trigger.classList.remove('s1-home-busy');
          trigger.removeAttribute('aria-busy');
        }
        state.view = 'legacy';
        state.homeContext = null;
        return openLab(id, 0);
      }
      state.view = 'opening';
      transitionSwap(() => {
        if (token !== state.navToken || !sessionValid(session)) return;
        const mountMain = byId('main');
        if (!mountMain) return;
        mountWorkspace(mountMain, detail, session, token);
      });
    })();
  }

  function mountWorkspace(main, detail, session, token) {
    if (token !== state.navToken || !sessionValid(session)) return;
    if (!(
      detail && typeof detail === 'object'
      && detail.showcase_key === 'rc-lowpass'
      && detail.kind === 'experiment'
      && detail.mode === 'practice'
      && detail.published === true
      && !detail.archived
      && !detail.submitted_at
      && window.ScopeRC && typeof window.ScopeRC.mount === 'function'
    )) return;
    disposeWorkspace();
    main.inert = false;
    main.classList.add('s1-main');
    main.classList.remove('s1-returning');
    main.removeAttribute('aria-busy');
    main.replaceChildren();
    const wsId = ++state.workspaceSeq;
    let release = null;
    try {
      release = window.ScopeRC.mount(main, {
        detail,
        api,
        onHome: () => {
          const ws = state.workspace;
          if (ws && ws.id === wsId && state.view === 'workspace') return returnHome();
        },
        onClassic: (tabIndex) => {
          const ws = state.workspace;
          if (ws && ws.id === wsId && state.view === 'workspace') classicFromWorkspace(ws.detailId, tabIndex);
        }
      });
    } catch (error) {
      state.workspace = null;
      main.replaceChildren();
      if (typeof toast === 'function') toast((error && error.message) || 'The live workspace could not open. Using the classic lab instead.');
      state.view = 'legacy';
      state.homeContext = null;
      return openLab(Number(detail.id) || 0, 0);
    }
    state.workspace = {
      id: wsId,
      release: typeof release === 'function' ? release : null,
      detailId: Number(detail.id),
      session,
      disposed: false
    };
    state.view = 'workspace';
    main.removeAttribute('aria-busy');
    main.setAttribute('tabindex', '-1');
    window.scrollTo(0, 0);
    try {
      main.focus({ preventScroll: true });
    } catch (_) {
      /* ignore */
    }
  }

  function classicFromWorkspace(id, tabIndex) {
    const numericId = Number(id);
    const safeId = Number.isFinite(numericId) ? numericId : 0;
    const rawTab = Number(tabIndex);
    const tab = Number.isFinite(rawTab) ? Math.max(0, Math.min(5, Math.trunc(rawTab))) : 0;
    prepareLegacyRoute();
    return openLab(safeId, tab);
  }

  function openLegacyAssignment(id) {
    const numericId = Number(id);
    const safeId = Number.isFinite(numericId) ? numericId : 0;
    prepareLegacyRoute();
    if (typeof openAssignment === 'function') return openAssignment(safeId);
  }

  function openValidation() {
    prepareLegacyRoute();
    if (typeof validation === 'function') return validation();
  }

  function goHome() {
    if (!user) return;
    if (user.staff) {
      if (typeof home === 'function') return home();
      return;
    }
    if (state.view === 'workspace') return returnHome();
    if (state.view === 'other') return closeOther();
    if (state.view === 'home') {
      window.scrollTo(0, 0);
      const title = byId('s1-home-title');
      try {
        title && title.focus({ preventScroll: true });
      } catch (_) {
        /* ignore */
      }
      return;
    }
    if (state.view === 'loading' || state.view === 'returning' || state.view === 'opening') return;
    return showHome();
  }

  window.S1Home = {
    showHome,
    retryHome,
    openFeatured,
    openOther,
    openAssignments,
    closeOther,
    openLegacyAssignment,
    openValidation,
    prepareLegacyRoute,
    returnHome,
    classicFromWorkspace,
    mountHeader,
    clearChrome,
    reset,
    goHome,
    finishTransition: finishTransitionNow,
    _state: state
  };
})();

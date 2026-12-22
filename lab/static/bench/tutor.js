// The tutor sits under every screen. It speaks one sentence at a time, and listens.

import { call, el, esc, notify, wait } from './net.js';
import { Recorder, hush, isMuted, mute, speak } from './voice.js';

const MIC = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.500 11.500a6.500 6.500 0 0 0 13 0M12 18v3"/></svg>';

export class Tutor {
  constructor(host) {
    this.host = host; this.turns = []; this.scene = null; this.level = 'simple';
    host.hidden = false;
    host.innerHTML = `
      <button class="cap" type="button" aria-label="Talk to the tutor">${MIC}</button>
      <div class="speech"><ol class="did" aria-live="polite"></ol><p class="say" aria-live="polite"></p><p class="extra" hidden></p></div>
      <div class="reply">
        <div class="chips"></div>
        <form><input name="q" autocomplete="off" maxlength="400" aria-label="Ask the tutor" placeholder="Ask anything"><button type="submit">Ask</button></form>
      </div>`;
    const q = (s) => host.querySelector(s);
    this.cap = q('.cap'); this.line = q('.say'); this.did = q('.did'); this.extra = q('.extra');
    this.chips = q('.chips'); this.input = q('input');
    q('form').addEventListener('submit', (e) => { e.preventDefault(); this.ask(this.input.value); this.input.value = ''; });
    this.input.addEventListener('focus', () => this.scene?.onAsk?.());
    this.cap.addEventListener('click', () => (this.recorder ? this.heard() : this.listen({ own: true })));
    addEventListener('keydown', (e) => {
      if (e.code !== 'Space' || e.repeat || e.target.closest('input,textarea,button,select,[role=button],dialog')) return;
      e.preventDefault();
      this.spaced = true;
      this.listen();
    });
    addEventListener('keyup', (e) => { if (e.code === 'Space' && this.spaced) { this.spaced = false; this.heard(); } });
  }

  close() { hush(); this.host.hidden = true; this.host.innerHTML = ''; }

  // ---- speaking

  async say(text, { clip, more = '', steps = [], chips = null, quiet = false, source = '', who = '' } = {}) {
    const turn = (this.turn = {});
    hush();
    this.extra.hidden = true;
    this.did.innerHTML = '';
    if (chips) this.offer(chips);
    for (const s of steps) {
      if (this.turn !== turn) return false;
      this.did.append(el(`<li>${esc(s)}</li>`));
      await wait(260);
    }
    if (who) this.did.append(el(`<li class="by who">${esc(who)}</li>`));
    if (source && steps.length) this.did.append(el(`<li class="by">${esc(source)}</li>`));
    if (this.turn !== turn) return false;
    this.line.innerHTML = text.split(/(\s+)/).map((w) => (w.trim() ? `<span>${esc(w)}</span>` : ' ')).join('');
    this.line.classList.toggle('long', text.length > 120);
    const words = [...this.line.children], ends = [];
    let at = 0;
    words.forEach((w) => { at += w.textContent.length + 1; ends.push(at / (text.length + 1)); });
    if (more) {
      this.extra.innerHTML = `<button type="button">Tell me more</button>`;
      this.extra.hidden = false;
      this.extra.firstChild.onclick = () => { this.extra.textContent = more; };
    }
    if (quiet) { words.forEach((w) => w.classList.add('on')); return true; }
    this.cap.classList.add('speaking');
    const ok = await speak(text, { clip, onProgress: (p) => words.forEach((w, k) => w.classList.toggle('on', (ends[k - 1] || 0) <= p + 0.015)) });
    if (this.turn === turn) { this.cap.classList.remove('speaking'); words.forEach((w) => w.classList.add('on')); }
    return ok;
  }

  stop() { this.turn = {}; hush(); this.cap.classList.remove('speaking'); }

  offer(chips) {
    this.chips.innerHTML = '';
    for (const c of chips.slice(0, 3)) {
      const b = el(`<button type="button">${esc(c.label || c)}</button>`);
      b.onclick = () => (c.run ? c.run() : this.ask(c.ask || c));
      this.chips.append(b);
    }
  }

  // ---- listening

  // In a viva the microphone opens by itself after each question and closes when you stop talking.
  async listen({ own = false } = {}) {
    if (this.recorder) return;
    this.scene?.onAsk?.();
    const exam = this.scene?.oral?.wantsVoice ? this.scene.oral : null;
    if (exam && own) exam.handsFree = true;
    this.stop();
    const r = (this.recorder = new Recorder());
    r.onLimit = () => this.heard();
    if (exam) { r.onQuiet = () => this.heard(); r.onNothing = () => this.deaf(); }
    this.cap.classList.add('listening');
    if (!exam) this.line.innerHTML = '<span class="on">I\'m listening.</span>';
    try {
      this.opening = r.start((v) => this.cap.style.setProperty('--level', v.toFixed(2)));
      await this.opening;
    } catch (e) {
      this.recorder = null;
      this.cap.classList.remove('listening');
      if (exam) exam.handsFree = false;
      this.say(e.message, { quiet: true });
      this.input.focus();
    }
  }

  async deaf() { // nobody spoke: close the microphone without a word
    const r = this.recorder;
    if (!r) return;
    this.recorder = null;
    this.cap.classList.remove('listening');
    await r.stop().catch(() => {});
  }

  async heard() {
    const r = this.recorder;
    if (!r) return;
    try { await this.opening; } catch { return; }
    this.recorder = null;
    this.cap.classList.remove('listening');
    if (this.scene?.oral?.wantsVoice) this.scene.oral.writing(); else this.think('Writing down what you said');
    try {
      await r.stop();
      const text = (await r.text()).trim();
      if (!text && this.scene?.oral?.wantsVoice) { notify("I didn't catch that. Press the yellow button and say it again."); return; }
      if (!text) { this.say("I didn't catch that. Try again, a little closer to the microphone.", { quiet: true }); return; }
      if (this.scene?.onSpoken?.(text)) return;
      this.ask(text);
    } catch (e) { this.say(e.message, { quiet: true }); }
  }

  think(label) {
    this.turn = {};
    this.did.innerHTML = '';
    this.extra.hidden = true;
    this.line.innerHTML = `<span class="on">${esc(label)}</span><i class="dots"></i>`;
  }

  async ask(text) {
    text = String(text || '').trim();
    if (!text) { this.input.focus(); return; }
    if (this.scene?.onAnswer?.(text)) return;
    this.scene?.onAsk?.(true);
    this.stop();
    this.think(`“${text}”`);
    const turn = this.turn, lab = this.scene?.key;
    try {
      if (this.scene?.exam) { // in an exam the server decides if there is a hint left, and logs it
        const r = await call(`labs/${this.scene.meta.id}/ask`, { text });
        if (this.turn === turn) this.say(r.answer, { quiet: true, source: r.source, steps: ['Used one hint'], chips: [] });
        return;
      }
      const r = await call(lab ? `tutor/${lab}/ask` : 'tutor/ask', {
        text, level: this.level === 'engineer' ? 'engineer' : 'simple', turns: this.turns.slice(-8), page: this.scene?.mode || '', ...(lab ? { settings: this.scene.settings(), scope: this.scene.scopeState?.(), missing: this.scene.recall?.().missing?.idea } : {}),
      });
      if (this.turn !== turn) return;
      this.turns.push(`Student: ${text}`, `Tutor: ${r.say}`);
      const own = r.chips?.length ? r.chips : null;
      const handled = await this.perform(r.actions, r); // 'moved' means another page is open now, and the answer still counts
      const offer = this.scene?.takeOffer?.() || [];
      if (!handled || handled === 'moved') await this.say(r.say, { clip: r.clips?.say, steps: r.steps, more: r.more, source: r.source, chips: [...offer, ...(own || this.scene?.chips?.() || [])] });
      this.scene?.onAnswered?.();
    } catch (e) { if (this.turn === turn) this.say(e.message, { quiet: true }); }
  }
}

export function soundToggle() {
  const icon = () => (isMuted()
    ? '<svg viewBox="0 0 24 24"><path d="M4 9v6h4l5 4V5L8 9zM17 9l5 6M22 9l-5 6"/></svg>'
    : '<svg viewBox="0 0 24 24"><path d="M4 9v6h4l5 4V5L8 9zM16.500 9a4 4 0 0 1 0 6M19 6.500a8 8 0 0 1 0 11"/></svg>');
  const b = el(`<button type="button" class="icon">${icon()}</button>`);
  const name = () => { b.setAttribute('aria-label', isMuted() ? 'Turn the voice on' : 'Turn the voice off'); b.innerHTML = icon(); };
  name();
  b.onclick = () => { mute(!isMuted()); name(); notify(isMuted() ? 'Voice off. Captions stay on.' : 'Voice on.'); };
  return b;
}


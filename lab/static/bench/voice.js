// The tutor's mouth and ears. Recorded lines when we have them, the computer's voice when not.

import { call } from './net.js';

let recorded = {}, muted = localStorageGet('mute') === '1', now = null, serverVoice = false;

function localStorageGet(k) { try { return localStorage.getItem(k); } catch { return null; } }

export const setVoices = (v, server) => { recorded = v || {}; serverVoice = !!server; };
export const isMuted = () => muted;
export function mute(on) {
  muted = on;
  try { localStorage.setItem('mute', on ? '1' : '0'); } catch { /* private window */ }
  if (on) hush();
}

export function hush() {
  const was = now;
  now = null;
  was?.stop();
}

function pickVoice() {
  const all = speechSynthesis.getVoices().filter((v) => v.lang.startsWith('en'));
  const rank = [/natural.*(aria|jenny|ava|emma)|(aria|jenny|ava|emma).*natural/i, /natural/i, /google us/i, /zira|samantha/i];
  for (const r of rank) { const v = all.find((q) => r.test(q.name)); if (v) return v; }
  return all.find((v) => v.lang === 'en-US') || all[0];
}

// How a line sounds: units as words. The caption keeps the symbols.
export const aloud = (s) => s
  .replace(/(\d) ?kΩ/g, '$1 kiloohms').replace(/(\d) ?Ω/g, '$1 ohms').replace(/(\d) ?kHz/g, '$1 kilohertz').replace(/(\d) ?Hz/g, '$1 hertz')
  .replace(/(\d) ?Vpp/g, '$1 volts peak to peak').replace(/(\d) ?mV/g, '$1 millivolts').replace(/(\d) ?V\b/g, '$1 volts')
  .replace(/(\d) ?µA/g, '$1 microamps').replace(/(\d) ?mA/g, '$1 milliamps').replace(/(\d) ?nF/g, '$1 nanofarads').replace(/\bR(\d)/g, 'R $1').replace(/\bC(\d)/g, 'C $1').replace(/\b(R|C)(C|E|F|I|L)\b/g, '$1 $2').replace(/\b(A|D)C\b/g, '$1 C').replace(/\bRMS\b/g, 'R M S');

// Says a line. onProgress gets 0..1 so the caption can follow. Resolves true if it finished.
export function speak(text, { clip, onProgress = () => {} } = {}) {
  hush();
  const guess = 0.6 + text.length * 0.062;
  return new Promise((done) => {
    const job = { stop: () => {} };
    now = job;
    let raf, over = false;
    const finish = (ok) => {
      if (over) return;
      over = true;
      cancelAnimationFrame(raf);
      if (now === job) now = null;
      if (ok) onProgress(1);
      done(ok);
    };
    const byClock = (seconds) => {
      const t0 = performance.now();
      const f = () => {
        const p = (performance.now() - t0) / 1000 / seconds;
        if (over) return;
        if (p >= 1) return finish(true);
        onProgress(p);
        raf = requestAnimationFrame(f);
      };
      f();
    };
    const byAudio = (src) => {
      const a = new Audio(src);
      job.stop = () => { a.pause(); finish(false); };
      const f = () => { if (over) return; onProgress(a.duration ? a.currentTime / a.duration : 0); raf = requestAnimationFrame(f); };
      a.onplaying = f;
      a.onended = () => finish(true);
      a.onerror = () => (job.stop = () => finish(false), byClock(guess));
      a.play().catch(() => { job.stop = () => finish(false); byClock(guess); });
    };
    if (muted) { job.stop = () => finish(false); return byClock(guess * 0.75); }
    if (clip && recorded[clip]) return byAudio(`/static/bench/voice/${clip}.mp3`);
    if (serverVoice) {
      job.stop = () => finish(false);
      call('tutor/say', { text: aloud(text) }).then((b) => { if (!over) byAudio(URL.createObjectURL(b)); }).catch(() => { if (!over) byClock(guess); });
      return undefined;
    }
    const v = 'speechSynthesis' in window && pickVoice();
    if (!v) { job.stop = () => finish(false); return byClock(guess); }
    const u = new SpeechSynthesisUtterance(aloud(text));
    u.voice = v; u.lang = v.lang; u.rate = 1.02;
    let real = false;
    u.onstart = () => { real = true; };
    u.onboundary = (e) => onProgress(e.charIndex / u.text.length);
    u.onend = () => finish(true);
    u.onerror = () => { if (!over) byClock(guess); };
    job.stop = () => { speechSynthesis.cancel(); finish(false); };
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
    setTimeout(() => { if (!real && !over) { speechSynthesis.cancel(); byClock(guess); } }, 3000);
  });
}
if ('speechSynthesis' in window) speechSynthesis.getVoices();

// ---- ears

function wav(samples) {
  const b = new ArrayBuffer(44 + samples.length * 2), d = new DataView(b);
  const word = (at, s) => [...s].forEach((c, k) => d.setUint8(at + k, c.charCodeAt(0)));
  word(0, 'RIFF'); d.setUint32(4, 36 + samples.length * 2, true); word(8, 'WAVEfmt ');
  d.setUint32(16, 16, true); d.setUint16(20, 1, true); d.setUint16(22, 1, true);
  d.setUint32(24, 16000, true); d.setUint32(28, 32000, true); d.setUint16(32, 2, true); d.setUint16(34, 16, true);
  word(36, 'data'); d.setUint32(40, samples.length * 2, true);
  samples.forEach((s, k) => d.setInt16(44 + k * 2, Math.max(-1, Math.min(1, s)) * 32767, true));
  return new Blob([b], { type: 'audio/wav' });
}

export class Recorder {
  // Records until stop(). onLevel gets loudness 0..1 for the button's ring.
  // onQuiet fires when somebody spoke and then stopped, onNothing when nobody spoke at all.
  async start(onLevel = () => {}, limit = 18) {
    hush();
    if (!navigator.mediaDevices?.getUserMedia) throw Error('This browser cannot use the microphone here. Type instead.');
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch {
      throw Error('The microphone is blocked. Allow it in the address bar, or type instead.');
    }
    this.chunks = [];
    this.rec = new MediaRecorder(this.stream);
    this.rec.ondataavailable = (e) => this.chunks.push(e.data);
    this.ended = new Promise((r) => { this.rec.onstop = r; });
    this.rec.start();
    this.audio = new AudioContext();
    const meter = this.audio.createAnalyser(), data = new Float32Array(512);
    this.audio.createMediaStreamSource(this.stream).connect(meter);
    meter.fftSize = 512;
    const t0 = performance.now();
    let room = 0.02, spoke = 0, last = 0;
    const f = () => {
      if (!this.stream) return;
      meter.getFloatTimeDomainData(data);
      const level = Math.min(1, Math.sqrt(data.reduce((a, x) => a + x * x, 0) / 512) * 7), now = performance.now();
      onLevel(level);
      if (now - t0 < 350) room = Math.max(room, Math.min(level, 0.25));
      else if (level > Math.max(0.05, room * 1.8)) { spoke += 1; last = now; }
      if (spoke > 12 && now - last > 1700) { spoke = 0; this.onQuiet?.(); return; }
      if (spoke <= 12 && now - t0 > 9000) { this.onNothing?.(); return; }
      requestAnimationFrame(f);
    };
    f();
    this.timer = setTimeout(() => this.onLimit?.(), limit * 1000);
  }

  async stop() {
    clearTimeout(this.timer);
    this.rec.stop();
    await this.ended;
    this.stream.getTracks().forEach((t) => t.stop());
    this.stream = null;
    const raw = await new Blob(this.chunks).arrayBuffer();
    this.buffer = await this.audio.decodeAudioData(raw);
    this.audio.close();
    return this.buffer;
  }

  async text() {
    const n = Math.ceil(this.buffer.duration * 16000), off = new OfflineAudioContext(1, n, 16000);
    const src = off.createBufferSource();
    src.buffer = this.buffer; src.connect(off.destination); src.start();
    const form = new FormData();
    form.append('file', wav((await off.startRendering()).getChannelData(0)), 'question.wav');
    return (await call('tutor/hear', form)).text;
  }
}


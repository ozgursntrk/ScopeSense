// Real sound through the simulated circuit. Dry and wet run in step, so switching is instant.

import { look } from './paper.js';

export class SoundBench {
  constructor(paper) {
    this.paper = paper; this.wet = true;
    this.ctx = new AudioContext();
    this.dryGain = this.ctx.createGain(); this.wetGain = this.ctx.createGain();
    this.dryGain.gain.value = 0;
    this.dryTap = this.tap(); this.wetTap = this.tap();
    this.dryGain.connect(this.ctx.destination); this.wetGain.connect(this.ctx.destination);
  }

  tap() { const a = this.ctx.createAnalyser(); a.fftSize = 2048; return a; }

  async load(url) { return this.ctx.decodeAudioData(await (await fetch(url)).arrayBuffer()); }

  play(buffer) {
    this.src?.stop();
    // one shared level, so the circuit's loss stays audible
    const d = buffer.getChannelData(0);
    let peak = 0;
    for (let k = 0; k < d.length; k += 3) peak = Math.max(peak, Math.abs(d[k]));
    this.level = this.level || this.ctx.createGain();
    this.level.gain.value = 0.9 / Math.max(0.05, peak);
    this.src = this.ctx.createBufferSource();
    this.src.buffer = buffer; this.src.loop = true; this.src.loopEnd = buffer.duration;
    this.src.connect(this.level);
    this.level.disconnect();
    this.level.connect(this.dryTap); this.level.connect(this.dryGain);
    this.rewire();
    this.src.start();
    this.ctx.resume();
    this.playing = true;
    let last = performance.now();
    const f = (t) => {
      if (!this.playing) return;
      const dt = Math.min(0.05, (t - last) / 1000);
      last = t;
      this.paper.sound(this.frames(dt), dt);
      requestAnimationFrame(f);
    };
    requestAnimationFrame(f);
  }

  // Loudest point of each short slice: enough to see the voice on paper.
  frames(dt) {
    const n = 6, size = 2048, a = new Float32Array(size), b = new Float32Array(size);
    this.dryTap.getFloatTimeDomainData(a); this.wetTap.getFloatTimeDomainData(b);
    const span = Math.min(size, Math.round(dt * this.ctx.sampleRate)), out = [];
    const { scaleIn, scaleOut, restIn = 0, restOut = 0 } = this.shape;
    for (let k = 0; k < n; k++) {
      const from = size - span + Math.floor((k * span) / n), to = size - span + Math.floor(((k + 1) * span) / n);
      let p = 0, q = 0;
      for (let j = from; j < to; j++) { if (Math.abs(a[j]) > Math.abs(p)) p = a[j]; if (Math.abs(b[j]) > Math.abs(q)) q = b[j]; }
      out.push([restIn + p * scaleIn, restOut + q * scaleOut]);
    }
    return out;
  }

  rewire() { // rebuild the wet path for the current part values
    if (!this.level) return;
    this.chain?.forEach((n) => n.disconnect());
    const c = this.ctx, v = this.paper.values, key = this.paper.lab.key;
    if (key === 'rc-lowpass') {
      const k = Math.tan(Math.PI * Math.min(0.49, 1 / (2 * Math.PI * v.r * 1e-7) / c.sampleRate));
      this.chain = [c.createIIRFilter([k / (1 + k), k / (1 + k)], [1, (k - 1) / (k + 1)])];
      this.shape = { scaleIn: 1, scaleOut: 1 };
    } else if (key === 'opamp-integrator') { // the same first-order leak, upside down
      const k = Math.tan(Math.PI * Math.min(0.49, 1 / (2 * Math.PI * v.rf * 1e-7) / c.sampleRate)), g = -2;
      this.chain = [c.createIIRFilter([(g * k) / (1 + k), (g * k) / (1 + k)], [1, (k - 1) / (k + 1)])];
      this.shape = { scaleIn: 0.8, scaleOut: (0.8 * v.rf) / 1000 / -g };
    } else {
      const w = c.createWaveShaper(), n = 1025, curve = new Float32Array(n);
      if (key === 'diode-halfwave') {
        this.paper.recurve();
        for (let k = 0; k < n; k++) curve[k] = look(this.paper.curve, ((k / (n - 1)) * 2 - 1) * v.a) / v.a;
        this.shape = { scaleIn: v.a, scaleOut: v.a };
        this.chain = [w];
      } else {
        const t = this.paper.transfer, rest = this.paper.sim.in[0], at = (x) => {
          const q = Math.max(0, Math.min(t.out.length - 1.001, ((x - t.from) / (t.to - t.from)) * (t.out.length - 1))), i = Math.floor(q);
          return t.out[i] + (t.out[i + 1] - t.out[i]) * (q - i);
        };
        const base = at(rest);
        for (let k = 0; k < n; k++) curve[k] = (at(rest + ((k / (n - 1)) * 2 - 1) * 0.7) - base) / 5;
        this.shape = { scaleIn: 0.7, scaleOut: 5, restIn: rest, restOut: base };
        this.chain = [w];
      }
      w.curve = curve; w.oversample = '4x';
    }
    let node = this.level;
    for (const n of this.chain) { node.connect(n); node = n; }
    node.connect(this.wetTap); node.connect(this.wetGain);
  }

  hear(wet) {
    this.wet = wet;
    const t = this.ctx.currentTime;
    this.wetGain.gain.setTargetAtTime(wet ? 1 : 0, t, 0.015);
    this.dryGain.gain.setTargetAtTime(wet ? 0 : 1, t, 0.015);
  }

  stop() { this.playing = false; try { this.src?.stop(); } catch { /* not started */ } }
  close() { this.stop(); this.ctx.close(); }
}

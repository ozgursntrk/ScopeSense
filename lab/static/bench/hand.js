// Your hand is the input signal. MediaPipe finds the hand, its height becomes a voltage.
// Everything runs in this browser. No picture leaves the computer.

const PALM = [0, 5, 9, 13, 17];
const LINKS = [[0, 5], [5, 9], [9, 13], [13, 17], [17, 0], [5, 6], [6, 7], [7, 8], [9, 10], [10, 11], [11, 12], [13, 14], [14, 15], [15, 16], [17, 18], [18, 19], [19, 20], [0, 1], [1, 2], [2, 3], [3, 4]];
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

// One Euro filter: calm while the hand rests, quick when it moves.
export class Steady {
  constructor(calm = 1.4, quick = 5) { this.calm = calm; this.quick = quick; this.x = null; this.v = 0; }

  next(x, dt) {
    if (this.x === null) { this.x = x; return x; }
    const gate = (hz) => 1 / (1 + 1 / (2 * Math.PI * hz * dt));
    this.v += ((x - this.x) / dt - this.v) * gate(1.2);
    this.x += (x - this.x) * gate(this.calm + this.quick * Math.abs(this.v));
    return this.x;
  }
}

// The paper is as high as this student's own reach. It starts small, so an easy move already fills it,
// grows at once when the hand goes further, and comes back slowly.
export class Reach {
  constructor() { this.top = 0.4; this.bottom = 0.68; }

  level(y, dt) {
    const back = 1 - Math.exp(-dt / 25);
    this.top = y < this.top ? y : Math.min(this.top + (0.4 - this.top) * back, this.bottom - 0.24);
    this.bottom = y > this.bottom ? y : Math.max(this.bottom + (0.68 - this.bottom) * back, this.top + 0.24);
    return clamp(1 - (2 * (y - this.top)) / (this.bottom - this.top), -1, 1);
  }
}

export class HandCamera {
  // onHand(level, seen): level is -1 to 1, seen is false while the hand is out of the picture
  constructor(view, onHand) {
    this.view = view; this.onHand = onHand;
    this.steady = new Steady(); this.reach = new Reach();
    this.level = 0; this.lost = 0; this.count = 0; this.seen = 0; this.took = 0;
  }

  async start() {
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 }, facingMode: 'user' } });
    } catch {
      throw Error('The camera is blocked or missing. Your mouse still works.');
    }
    this.stream = stream;
    const video = (this.video = document.createElement('video'));
    video.muted = video.playsInline = true;
    video.srcObject = stream;
    await video.play();
    this.ctx = this.view.getContext('2d');
    this.worker = new Worker(new URL('hand-worker.js', import.meta.url));
    await new Promise((ok, no) => {
      this.worker.onerror = () => no(Error('Hand tracking could not start. Your mouse still works.'));
      this.worker.onmessage = ({ data }) => (data.ready ? ok() : no(Error('Hand tracking could not start. Your mouse still works.')));
      this.worker.postMessage({ start: true });
    });
    this.worker.onmessage = ({ data }) => this.found(data);
    this.next();
  }

  next() { // one picture at a time, always the newest
    const { video } = this;
    if (!this.stream) return;
    const send = async () => {
      if (!this.stream) return;
      if (video.readyState < 2) { this.next(); return; }
      const h = 360, w = Math.round((h * video.videoWidth) / video.videoHeight);
      const picture = await createImageBitmap(video, { resizeWidth: w, resizeHeight: h, resizeQuality: 'low' }).catch(() => null);
      if (!this.stream) { picture?.close(); return; }
      if (picture) this.worker.postMessage({ picture, at: performance.now() }, [picture]); else this.next();
    };
    if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(send); else setTimeout(send, 33);
  }

  found({ at, hand }) {
    if (!this.stream) return;
    const now = performance.now(), dt = clamp((at - (this.at || at - 33)) / 1000, 0.008, 0.25);
    this.at = at; this.count++; this.took += (now - at - this.took) * 0.1;
    if (hand) {
      this.seen++; this.lost = 0;
      const y = PALM.reduce((a, k) => a + hand[k][1], 0) / 5;
      this.speed = this.y === undefined ? 0 : (y - this.y) / dt;
      this.y = y;
      this.level = this.reach.level(this.steady.next(y, dt), dt);
      this.onHand(this.level, true);
    } else if (this.y !== undefined) {
      this.lost += dt;
      const edge = this.level > 0.75 && this.speed < 0 ? 1 : this.level < -0.75 && this.speed > 0 ? -1 : null; // it left over the edge
      if (edge !== null && this.lost < 1.2) this.level = edge;
      else if (this.lost > 0.35) this.level *= Math.exp(-dt / 0.4); // let go slowly instead of freezing
      this.onHand(this.level, this.lost < 0.35);
    } else this.onHand(0, false);
    this.paint(hand);
    this.next();
  }

  paint(hand) {
    const { view, ctx, video, reach } = this, w = view.width, h = view.height, X = (x) => (1 - x) * w;
    ctx.save(); ctx.translate(w, 0); ctx.scale(-1, 1); ctx.drawImage(video, 0, 0, w, h); ctx.restore();
    ctx.fillStyle = 'rgba(22,36,43,.28)'; ctx.fillRect(0, 0, w, h);
    ctx.lineCap = 'round';
    if (hand) {
      ctx.strokeStyle = '#f6f9f3'; ctx.lineWidth = 3; ctx.beginPath();
      for (const [a, b] of LINKS) { ctx.moveTo(X(hand[a][0]), hand[a][1] * h); ctx.lineTo(X(hand[b][0]), hand[b][1] * h); }
      ctx.stroke();
    }
    // the reach of this hand, and where it is now
    const x = w - 18, top = reach.top * h, bottom = reach.bottom * h, y = bottom - ((this.level + 1) / 2) * (bottom - top);
    ctx.strokeStyle = '#f6f9f3'; ctx.lineWidth = 4; ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, bottom); ctx.stroke();
    ctx.fillStyle = '#ffd23f'; ctx.beginPath(); ctx.arc(x, y, 10, 0, 7); ctx.fill();
    if (!hand) {
      ctx.fillStyle = '#f6f9f3'; ctx.font = '600 17px Bricolage, sans-serif'; ctx.textAlign = 'center';
      ctx.fillText('Show me one hand', w / 2 - 10, h / 2 + 6);
    }
  }

  stop() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.worker?.terminate(); this.worker = null;
  }
}

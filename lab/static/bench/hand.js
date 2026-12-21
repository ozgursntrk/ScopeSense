// Your hand is the input signal. MediaPipe finds the hand, its height becomes a voltage.
// Everything runs in this browser. No picture leaves the computer.

const ROOT = '/static/bench/hands/';
let loading;

function script() {
  loading ||= new Promise((ok, no) => {
    const s = document.createElement('script');
    s.src = `${ROOT}hands.js`;
    s.onload = ok;
    s.onerror = () => { loading = null; no(Error('Hand tracking files are missing.')); };
    document.head.append(s);
  });
  return loading;
}

export class HandCamera {
  constructor(view, onHand) { this.view = view; this.onHand = onHand; }

  async start() {
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480, facingMode: 'user' } });
    } catch {
      throw Error('The camera is blocked or missing. Your mouse still works.');
    }
    this.stream = stream;
    const video = this.video = document.createElement('video');
    video.muted = video.playsInline = true;
    video.srcObject = stream;
    await video.play();
    await script();
    this.model = new window.Hands({ locateFile: (f) => ROOT + f });
    this.model.setOptions({ maxNumHands: 1, modelComplexity: 0, minDetectionConfidence: 0.5, minTrackingConfidence: 0.5 });
    this.model.onResults((r) => this.found(r));
    await this.model.initialize();
    this.ctx = this.view.getContext('2d');
    const loop = async () => {
      if (!this.stream) return;
      if (video.readyState >= 2) await this.model.send({ image: video }).catch(() => {});
      requestAnimationFrame(loop);
    };
    loop();
  }

  found(r) {
    if (!this.stream) return;
    const { view, ctx } = this, w = view.width, h = view.height, hand = r.multiHandLandmarks?.[0];
    ctx.save();
    ctx.translate(w, 0); ctx.scale(-1, 1);
    ctx.drawImage(r.image, 0, 0, w, h);
    ctx.restore();
    if (!hand) { this.onHand(null); return; }
    const palm = [0, 5, 9, 13, 17].map((k) => hand[k]);
    const x = palm.reduce((a, p) => a + p.x, 0) / 5, y = palm.reduce((a, p) => a + p.y, 0) / 5;
    ctx.fillStyle = '#ffd23f';
    ctx.beginPath(); ctx.arc((1 - x) * w, y * h, 11, 0, 7); ctx.fill();
    ctx.fillStyle = '#16242b';
    ctx.beginPath(); ctx.arc((1 - x) * w, y * h, 4, 0, 7); ctx.fill();
    this.onHand(Math.max(-1, Math.min(1, (0.5 - y) / 0.3)));
  }

  stop() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.model?.close().catch(() => {});
  }
}

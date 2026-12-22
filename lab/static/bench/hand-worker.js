// Finds one hand in each picture, away from the page, so the paper never stutters.
/* global importScripts, exports */
self.exports = {};
importScripts('hands/vision.js');
const { HandLandmarker } = self.exports;
let model = null, last = 0;

self.onmessage = async ({ data }) => {
  if (data.start) {
    const at = new URL('hands/', self.location.href).href;
    try {
      model = await HandLandmarker.createFromOptions(
        { wasmLoaderPath: `${at}vision_wasm_internal.js`, wasmBinaryPath: `${at}vision_wasm_internal.wasm` },
        { baseOptions: { modelAssetPath: `${at}hand_landmarker.task`, delegate: 'CPU' }, runningMode: 'VIDEO', numHands: 1,
          minHandDetectionConfidence: 0.35, minHandPresenceConfidence: 0.35, minTrackingConfidence: 0.35 });
      self.postMessage({ ready: true });
    } catch (e) { self.postMessage({ failed: String(e?.message || e) }); }
    return;
  }
  last = Math.max(last + 1, data.at); // the model wants a clock that only goes forward
  let hand = null;
  try { hand = model.detectForVideo(data.picture, last).landmarks[0] || null; } finally { data.picture.close(); }
  self.postMessage({ at: data.at, hand: hand && hand.map((p) => [p.x, p.y]) });
};

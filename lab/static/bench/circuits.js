// How each circuit is drawn. Wires are lists of points per node, so the paper can color
// them by voltage. Loops are the paths that charge travels.

const zigH = (x, y) => `M${x} ${y}h12l6-11 12 22 12-22 12 22 12-22 12 22 6-11h14`; // 98 wide
const zigV = (x, y) => `M${x} ${y}v10l-11 6 22 11-22 11 22 11-22 11 22 11-11 6v10`; // 87 tall
const gnd = (x, y) => `M${x} ${y}v12M${x - 15} ${y + 12}h30M${x - 9} ${y + 18}h18M${x - 3} ${y + 24}h6`;

// A diode on a slanted wire: triangle, bar, and the two wire halves that lead to it.
const slant = ([x0, y0], [x1, y1]) => {
  const l = Math.hypot(x1 - x0, y1 - y0), u = [(x1 - x0) / l, (y1 - y0) / l], m = [(x0 + x1) / 2, (y0 + y1) / 2];
  const at = (k) => [m[0] + u[0] * k, m[1] + u[1] * k], turn = `translate(${m}) rotate(${(Math.atan2(u[1], u[0]) * 180) / Math.PI})`;
  return { m, before: [[x0, y0], at(-15)], after: [at(15), [x1, y1]], d: `<path class="gate" transform="${turn}" d="M-15 -16v32l29-16z"/><path transform="${turn}" d="M15 -17v34"/>` };
};
const L = [20, 210], R = [220, 210], T = [120, 90], B = [120, 330];
const D1 = slant(L, T), D2 = slant(R, T), D3 = slant(B, L), D4 = slant(B, R);

const shared = {
  view: [460, 420],
  source: '<circle cx="70" cy="222" r="33"/><path d="M50 222c5-17 14-17 20 0s15 17 20 0"/>',
};

export const DRAWINGS = {
  'rc-lowpass': {
    view: shared.view,
    range: () => [-1.25, 1.25],
    ticks: [-1, 0, 1],
    nets: {
      in: [[[70, 189], [70, 110], [151, 110]]],
      out: [[[249, 110], [340, 110], [340, 208]]],
      gnd: [[[70, 255], [70, 330], [340, 330], [340, 232]]],
    },
    volts: (s) => ({ in: s.in, out: s.out, gnd: 0 }),
    parts: {
      V1: { d: shared.source, at: [70, 222], text: [116, 226, 'start'], size: [84, 84], label: (v) => `${v.f >= 1000 ? +(v.f / 1000).toPrecision(3) + ' kHz' : Math.round(v.f) + ' Hz'}` },
      R1: { d: `<path d="${zigH(151, 110)}"/>`, at: [200, 110], text: [200, 82, 'middle'], size: [116, 48], label: (v) => `R1  ${ohm(v.r)}` },
      C1: { d: '<path d="M312 208h56M312 232h56"/>', at: [340, 220], text: [382, 226, 'start'], size: [80, 58], note: [288, 228, 'end'], label: () => 'C1  100 nF' },
      gnd: { d: `<path d="${gnd(205, 330)}"/>` },
    },
    fill: { x: 316, w: 48, y0: 230, y1: 210 },
    nodes: { in: [110, 110], out: [340, 110] },
    leads: { in: { from: [110, 110], side: 'top' }, out: { from: [340, 110], side: 'top' } },
    loops: [{ path: [[70, 222], [70, 110], [340, 110], [340, 330], [70, 330], [70, 222]], flow: (s) => s.i / 1.4, n: 16 }],
    probes: { in: [70, 140], out: [340, 145], i: [200, 110] },
    hand: () => 1,
    slow: 1800, // a calm wave of the hand is already fast for this filter
  },
  'diode-halfwave': {
    view: shared.view,
    range: (v) => [-Math.max(1, v.a) * 1.22, Math.max(1, v.a) * 1.22],
    ticks: null,
    nets: {
      in: [[[70, 189], [70, 110], [178, 110]]],
      out: [[[222, 110], [340, 110], [340, 177]]],
      gnd: [[[70, 255], [70, 330], [340, 330], [340, 264]]],
    },
    volts: (s) => ({ in: s.in, out: s.out, gnd: 0 }),
    parts: {
      V1: { d: '<circle cx="70" cy="222" r="33"/><path d="M50 222l10-14 20 28 10-14"/>', at: [70, 222], text: [116, 226, 'start'], size: [84, 84], label: (v) => `${+v.a.toPrecision(3)} V peak` },
      D1: { d: '<path class="gate" d="M180 90v40l38-20z"/><path d="M220 88v44"/>', at: [200, 110], text: [200, 76, 'middle'], size: [84, 62], label: () => 'D1' },
      R1: { d: `<path d="${zigV(340, 177)}"/>`, at: [340, 220], text: [366, 226, 'start'], size: [60, 106], label: (v) => `R1  ${ohm(v.r)}` },
      gnd: { d: `<path d="${gnd(205, 330)}"/>` },
    },
    nodes: { in: [115, 110], out: [340, 110] },
    leads: { in: { from: [115, 110], side: 'top' }, out: { from: [340, 110], side: 'top' } },
    loops: [{ path: [[70, 222], [70, 110], [340, 110], [340, 330], [70, 330], [70, 222]], flow: (s) => s.i / 3.2, n: 16 }],
    probes: { in: [70, 140], out: [340, 145], i: [340, 300] },
    gates: (s) => ({ D1: s.i }),
    hand: (v) => v.a,
  },
  'bridge-reservoir': {
    view: [525, 420],
    range: () => [-11, 11],
    ticks: [-9, 0, 9],
    slow: 100,
    nets: {
      a: [[L, [87, 210]], D1.before, D3.after],
      b: [[[153, 210], R], D2.before, D4.after],
      out: [D1.after, D2.after, [T, [120, 45], [405, 45], [405, 167]], [[285, 45], [285, 198]]],
      gnd: [D3.before, D4.before, [B, [120, 375], [405, 375], [405, 254]], [[285, 222], [285, 375]]],
    },
    volts: (s) => ({ a: (s.out + s.in) / 2, b: (s.out - s.in) / 2, out: s.out, gnd: 0 }),
    parts: {
      V1: { d: '<circle cx="120" cy="210" r="33"/><path d="M100 210c5-17 14-17 20 0s15 17 20 0"/>', at: [120, 210], text: [120, 264, 'middle'], size: [74, 74], label: () => '50 Hz' },
      D1: { d: D1.d, at: D1.m, text: [48, 138, 'end'], size: [54, 54], note: [44, 118, 'end'], label: () => 'D1' },
      D2: { d: D2.d, at: D2.m, text: [192, 138, 'start'], size: [54, 54], note: [196, 116, 'start'], label: () => 'D2' },
      D3: { d: D3.d, at: D3.m, text: [48, 292, 'end'], size: [54, 54], label: () => 'D3' },
      D4: { d: D4.d, at: D4.m, text: [192, 292, 'start'], size: [54, 54], label: () => 'D4' },
      C1: { d: '<path d="M259 198h52M259 222h52"/>', at: [285, 210], text: [318, 216, 'start'], size: [72, 58], note: [285, 268, 'middle'], label: (v) => `${+(v.c * 1e6).toPrecision(3)} µF` },
      RL: { d: `<path d="${zigV(405, 167)}"/>`, at: [405, 210], text: [430, 216, 'start'], size: [56, 104], label: (v) => `RL ${ohm(v.rl)}` },
      gnd: { d: `<path d="${gnd(200, 375)}"/>` },
    },
    fill: { x: 263, w: 44, y0: 220, y1: 200, top: 8 },
    nodes: { in: L, out: [330, 45] },
    leads: { in: { from: L, side: 'top' }, out: { from: [330, 45], side: 'top' } },
    early: 0.055, // just before the peak, while the diodes still conduct
    loops: [
      { path: [[120, 210], L, T, [120, 45], [285, 45], [285, 375], [120, 375], B, R, [120, 210]], flow: (s) => (s.in > 0 ? s.i / 28 : 0), n: 15 },
      { path: [[120, 210], R, T, [120, 45], [285, 45], [285, 375], [120, 375], B, L, [120, 210]], flow: (s) => (s.in < 0 ? s.i / 28 : 0), n: 15 },
      { path: [[285, 210], [285, 45], [405, 45], [405, 375], [285, 375], [285, 210]], flow: (s, v) => ((s.out / v.rl) * 1000) / 16, n: 12 },
    ],
    probes: { in: [55, 210], out: [330, 45], i: [405, 300] },
    gates: (s) => { const on = Math.sqrt(Math.max(0, s.i) / 45); return s.in > 0 ? { D1: on, D4: on } : { D2: on, D3: on }; },
    hand: () => 9,
  },
  'opamp-integrator': {
    view: [460, 400],
    range: () => [-13, 13],
    ticks: [-10, 0, 10],
    nets: {
      in: [[[60, 217], [60, 190], [85, 190]]],
      inv: [[[183, 190], [240, 190]], [[200, 190], [200, 50], [261, 50]], [[200, 112], [221, 112]]],
      out: [[[330, 210], [410, 210]], [[279, 50], [370, 50], [370, 210]], [[319, 112], [370, 112]]],
      gnd: [[[60, 283], [60, 320]], [[240, 230], [215, 230], [215, 290]]],
    },
    volts: (s) => ({ in: s.in * 5, inv: 0, out: s.out, gnd: 0 }),
    parts: {
      V1: { d: '<circle cx="60" cy="250" r="33"/><path d="M42 262v-22h18v22h18v-22"/>', at: [60, 250], text: [104, 255, 'start'], size: [84, 84], label: (v) => (v.f >= 1000 ? `${+(v.f / 1000).toPrecision(3)} kHz` : `${Math.round(v.f)} Hz`) },
      RI: { d: `<path d="${zigH(85, 190)}"/>`, at: [134, 190], text: [134, 163, 'middle'], size: [104, 46], note: [134, 232, 'middle'], label: () => 'RI 1 kΩ' },
      CF: { d: '<path d="M261 24v52M279 24v52"/>', at: [270, 50], text: [292, 34, 'start'], size: [60, 60], note: [292, 88, 'start'], label: () => '100 nF' },
      RF: { d: `<path d="${zigH(221, 112)}"/>`, at: [270, 112], text: [270, 147, 'middle'], size: [106, 44], note: [380, 100, 'start'], label: (v) => `RF ${ohm(v.rf)}` },
      U1: { d: '<path d="M240 162v96l90-48z"/><path d="M250 190h12M250 230h12M256 224v12" stroke-width="2.4"/>', at: [280, 210], text: [290, 262, 'start'], size: [104, 112], label: () => 'Op-amp' },
      gnd: { d: `<path d="${gnd(60, 320)}"/>` },
      gnd2: { d: `<path d="${gnd(215, 290)}"/>` },
    },
    nodes: { in: [60, 190], inv: [200, 190], out: [410, 210] },
    notes: { inv: [178, 238, 'middle'], out: [410, 250, 'middle'] },
    leads: { in: { from: [60, 190], side: 'top' }, out: { from: [410, 210], side: 'top' } },
    loops: [
      { path: [[60, 320], [60, 190], [200, 190], [200, 50], [370, 50], [370, 210], [330, 210]], flow: (s) => s.i / 2.2, n: 13 },
      { path: [[200, 112], [370, 112]], flow: (s, v) => (-s.out / v.rf) * 450, n: 4, small: true },
    ],
    probes: { in: [60, 190], out: [410, 210], i: [134, 190] },
    hand: () => 1,
  },
  'bjt-bias': {
    view: shared.view,
    range: () => [-0.6, 10.8],
    ticks: [0, 5, 10],
    nets: {
      vcc: [[[50, 196], [50, 36], [290, 36], [290, 62]], [[160, 36], [160, 72]]],
      in: [[[160, 159], [160, 250]], [[160, 210], [243, 210]]],
      out: [[[290, 149], [290, 186]]],
      e: [[[290, 234], [290, 266]]],
      gnd: [[[50, 216], [50, 384], [290, 384], [290, 353]], [[160, 337], [160, 384]]],
    },
    volts: (s) => ({ in: s.in, out: s.out, e: s.e, vcc: 10, gnd: 0 }),
    parts: {
      V1: { d: '<path d="M28 196h44M38 206h24M28 216h44"/>', at: [50, 206], text: [80, 211, 'start'], size: [64, 50], label: () => '10 V' },
      R1: { d: `<path d="${zigV(160, 72)}"/>`, at: [160, 115], text: [140, 120, 'end'], size: [52, 104], label: () => '220 kΩ' },
      R2: { d: `<path d="${zigV(160, 250)}"/>`, at: [160, 293], text: [140, 298, 'end'], size: [52, 104], label: (v) => `R2 ${ohm(v.r2)}` },
      RC: { d: `<path d="${zigV(290, 62)}"/>`, at: [290, 105], text: [314, 110, 'start'], size: [52, 104], label: (v) => `RC ${ohm(v.rc)}` },
      RE: { d: `<path d="${zigV(290, 266)}"/>`, at: [290, 309], text: [314, 314, 'start'], size: [52, 104], label: () => 'RE 1 kΩ' },
      Q1: { d: '<circle cx="272" cy="210" r="36"/><path class="gate" d="M253 188v44" stroke-width="7"/><path d="M243 210h10M253 200l37-22M253 220l37 22"/><path class="solid" d="M288 241l-13-1 7-10z"/>', at: [272, 210], text: [312, 250, 'start'], size: [84, 84], note: [322, 210, 'start'], label: () => 'Q1' },
      gnd: { d: `<path d="${gnd(100, 384)}"/>` },
    },
    nodes: { in: [200, 210], out: [290, 168] },
    notes: { in: [196, 250, 'middle'] },
    leads: { in: { from: [200, 210], side: 'bottom' }, out: { from: [290, 168], side: 'top', by: 424 } },
    loops: [
      { path: [[50, 206], [50, 36], [290, 36], [290, 384], [50, 384], [50, 206]], flow: (s) => s.i / 1.3, n: 26 },
      { path: [[160, 36], [160, 384]], flow: () => 0.12, n: 6, small: true },
    ],
    probes: { in: [200, 210], out: [290, 168], e: [290, 250] },
    gates: (s) => ({ Q1: s.i / 1.6 }),
    hand: () => 1,
  },
};

function ohm(v) {
  return v >= 1000 ? `${+(v / 1000).toPrecision(3)} kΩ` : `${Math.round(v)} Ω`;
}

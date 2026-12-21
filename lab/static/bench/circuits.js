// How each circuit is drawn. Wires are lists of points per node, so the paper can color
// them by voltage. Loops are the paths that charge travels.

const zigH = (x, y) => `M${x} ${y}h12l6-11 12 22 12-22 12 22 12-22 12 22 6-11h14`; // 98 wide
const zigV = (x, y) => `M${x} ${y}v10l-11 6 22 11-22 11 22 11-22 11 22 11-11 6v10`; // 87 tall
const gnd = (x, y) => `M${x} ${y}v12M${x - 15} ${y + 12}h30M${x - 9} ${y + 18}h18M${x - 3} ${y + 24}h6`;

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
      { path: [[160, 36], [160, 384]], flow: (s) => 0.12, n: 6, small: true },
    ],
  },
};

function ohm(v) {
  return v >= 1000 ? `${+(v / 1000).toPrecision(3)} kΩ` : `${Math.round(v)} Ω`;
}

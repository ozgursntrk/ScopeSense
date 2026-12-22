// Draws any circuit in the style of the five taught ones. A drawing is a short list of positions:
// each two-legged part gets the two points it sits between, in the order of its pins. The rest,
// symbols, colored wires, labels, moving charge, follows from the netlist.

import { clamp, nice } from './net.js';

const zigH = (x, y) => `M${x - 49} ${y}h12l6-11 12 22 12-22 12 22 12-22 12 22 6-11h14`;
const zigV = (x, y) => `M${x} ${y - 43.5}v10l-11 6 22 11-22 11 22 11-22 11 22 11-11 6v10`;
const coil = (x, y, up) => `M${up ? `${x} ${y - 42}` : `${x - 42} ${y}`}${Array.from({ length: 4 }, () => (up ? 'a10.5 10.5 0 0 1 0 21' : 'a10.5 10.5 0 0 1 21 0')).join('')}`;
const earth = ([x, y, up]) => (up ? `M${x} ${y}v-10M${x - 15} ${y - 10}h30M${x - 9} ${y - 16}h18M${x - 3} ${y - 22}h6` : `M${x} ${y}v10M${x - 15} ${y + 10}h30M${x - 9} ${y + 16}h18M${x - 3} ${y + 22}h6`);
const WAVE = {
  sine: (x, y) => `M${x - 20} ${y}c5-17 14-17 20 0s15 17 20 0`,
  triangle: (x, y) => `M${x - 20} ${y}l10-14 20 28 10-14`,
  square: (x, y) => `M${x - 18} ${y + 11}v-22h18v22h18v-22`,
};

// Where the legs of a transistor or an op-amp come out, seen from its middle.
const LEGS = {
  Q: { c: [18, -24], b: [-29, 0], e: [18, 24] },
  M: { d: [18, -24], g: [-29, 0], s: [18, 24] },
  U: { out: [50, 0], top: [-40, -20], low: [-40, 20] },
};

const ring = (net, first, second, more = {}) => [net, {
  parts: { V1: [70, 110, 70, 330], [first]: [70, 110, 340, 110], [second]: [340, 110, 340, 330] },
  wires: { 0: [[[70, 330], [340, 330]]] }, ground: [[205, 330]], in: [108, 110], out: [340, 110],
  loops: [{ path: [[70, 220], [70, 110], [340, 110], [340, 330], [70, 330], [70, 220]], by: more.by || first }], ...more,
}];

const T = [120, 90], L = [20, 210], R = [220, 210], B = [120, 330];
const bridge = (parts, right, top = 'out', more = {}) => ({
  view: [right + 105, 420],
  parts: { V1: [20, 210, 220, 210], D1: [...L, ...T, 'l'], D2: [...R, ...T, 'r'], D3: [...B, ...L, 'l'], D4: [...B, ...R, 'r'], ...parts },
  wires: { 0: [[B, [120, 375], [right, 375]]], ...more.wires, [top]: [[T, [120, 45], [more.until || right, 45]], ...(more.wires?.[top] || [])] },
  ground: [[200, 375]], out: more.out || [310, 45], in: null,
  loops: [
    { path: [[120, 210], L, T, [120, 45], [right, 45], [right, 375], [120, 375], B, R, [120, 210]], by: 'D1' },
    { path: [[120, 210], R, T, [120, 45], [right, 45], [right, 375], [120, 375], B, L, [120, 210]], by: 'D2' },
  ],
});

// Voltage amplifiers share one plan: source on the left, divider, transistor, load on the right.
const stage = ({ rs, r2 = true, follower, ce }) => {
  const x = 240, b = x + (r2 ? 30 : 20), q = b + 118, c = q + 18, load = c + (ce ? 205 : 130), y = follower ? 266 : 168;
  return {
    view: [load + 105, 430],
    parts: {
      V1: [44, 210, 44, 384], ...(rs ? { RS: [44, 210, 160, 210], CI: [160, 210, x, 210] } : { CI: [44, 210, x, 210] }),
      R1: [b, 40, b, 210, 'l'], ...(r2 ? { R2: [b, 210, b, 384, 'l'] } : {}), ...(follower ? {} : { RC: [c, 40, c, 186, 'l'] }), RE: [c, 234, c, 384, 'l'],
      ...(ce ? { CE: [c + 64, 262, c + 64, 384] } : {}), CO: [c, y, load, y], RL: [load, y, load, 384],
    },
    legs: { Q1: { at: [q, 210], high: follower } },
    wires: {
      b: [[[x, 210], [q - 29, 210]]], 0: [[[44, 384], [load, 384]]], vcc: [[[b, 40], [c, 40]], ...(follower ? [[[c, 40], [c, 186]]] : [])],
      ...(ce ? { e: [[[c, 262], [c + 64, 262]]] } : {}),
    },
    rails: { vcc: [(b + c) / 2, 40] }, ground: [[(44 + b) / 2 + 40, 384]], in: [70, 210], out: [load, y],
    loops: [
      { path: [[c, 40], [c, 384]], by: 'RE', still: true },
      { path: [[load, y], [load, 384], [c, 384], [c, y], [load, y]], by: 'RL', n: 12 },
    ],
  };
};

const PLANS = Object.fromEntries([
  ring('V1 in 0|RS in out|RL out 0', 'RS', 'RL'),
  ring('V1 in 0|R1 in out|D1 out 0', 'R1', 'D1'),
  ring('V1 in 0|R1 in out|R2 out 0', 'R1', 'R2'),
  ring('V1 in 0|R1 in out|C1 out 0', 'R1', 'C1'),
  ring('V1 in 0|D1 in out|R1 out 0', 'D1', 'R1', { by: 'R1' }),
  ring('V1 in 0|C1 in out|R1 out 0', 'C1', 'R1', { by: 'R1' }),
  ['V1 in 0|R1 in out|D1 0 out|D2 out 0', {
    parts: { V1: [60, 110, 60, 330], R1: [60, 110, 250, 110], D1: [250, 330, 250, 110], D2: [370, 110, 370, 330] },
    wires: { out: [[[250, 110], [370, 110]]], 0: [[[60, 330], [370, 330]]] }, ground: [[160, 330]], in: [90, 110], out: [370, 110], view: [470, 420],
    loops: [
      { path: [[60, 220], [60, 110], [370, 110], [370, 330], [60, 330], [60, 220]], by: 'D2' },
      { path: [[60, 220], [60, 330], [250, 330], [250, 110], [60, 110], [60, 220]], by: 'D1' },
    ],
  }],
  ['V1 in 0|D1 in out|R1 out 0|C1 out 0', {
    parts: { V1: [60, 110, 60, 330], D1: [60, 110, 250, 110], R1: [250, 110, 250, 330], C1: [410, 110, 410, 330] },
    wires: { out: [[[250, 110], [410, 110]]], 0: [[[60, 330], [410, 330]]] }, ground: [[150, 330]], in: [90, 110], out: [330, 110], view: [510, 420],
    loops: [{ path: [[60, 220], [60, 110], [410, 110], [410, 330], [60, 330], [60, 220]], by: 'D1' }, { path: [[250, 110], [250, 330]], by: 'R1', still: true }],
  }],
  ['V1 a b|D1 a out|D2 b out|D3 0 a|D4 0 b|RL out 0', bridge({ RL: [405, 45, 405, 375] }, 405)],
  ['V1 a b|D1 a out|D2 b out|D3 0 a|D4 0 b|RL out 0|C1 out 0', bridge({ C1: [285, 45, 285, 375], RL: [405, 45, 405, 375] }, 405)],
  ['V1 a b|D1 a out|D2 b out|D3 0 a|D4 0 b|RL out 0|C1 out 0|C2 out 0', bridge({ C1: [264, 45, 264, 375], C2: [410, 45, 410, 375], RL: [545, 45, 545, 375] }, 545)],
  ['V1 a b|D1 a c|D2 b c|D3 0 a|D4 0 b|C1 c 0|R1 c out|D5 0 out|RL out 0', bridge(
    { C1: [255, 45, 255, 375], R1: [255, 45, 400, 45], D5: [400, 375, 400, 45], RL: [525, 45, 525, 375] }, 525, 'c', { until: 255, wires: { out: [[[400, 45], [525, 45]]] }, out: [465, 45] },
  )],
  ['V1 vcc 0|RADJ vcc x|RB x b|RC vcc out|RE e 0|Q1 out b e', {
    parts: { RADJ: [104, 40, 104, 210], RB: [104, 210, 243, 210], RC: [290, 40, 290, 186], RE: [290, 234, 290, 384] },
    legs: { Q1: { at: [272, 210] } }, wires: { vcc: [[[104, 40], [290, 40]]] }, rails: { vcc: [196, 40] }, ground: [[290, 384]], in: null, out: [290, 168],
    loops: [{ path: [[290, 40], [290, 384]], by: 'RC', still: true }, { path: [[104, 40], [104, 210], [243, 210]], by: 'RB', still: true, n: 5, small: true }],
  }],
  ['V1 vcc 0|R1 vcc b|R2 b 0|RC vcc out|RE e 0|Q1 out b e', {
    parts: { R1: [150, 40, 150, 210, 'l'], R2: [150, 210, 150, 384, 'l'], RC: [290, 40, 290, 186], RE: [290, 234, 290, 384] },
    legs: { Q1: { at: [272, 210] } }, wires: { vcc: [[[150, 40], [290, 40]]], b: [[[150, 210], [243, 210]]], 0: [[[150, 384], [290, 384]]] }, rails: { vcc: [220, 40] }, ground: [[220, 384]], in: null, out: [290, 168],
    loops: [{ path: [[290, 40], [290, 384]], by: 'RC', still: true }],
  }],
  ['V1 drv 0|VCC vcc 0|RB drv b|RC vcc out|Q1 out b 0', {
    parts: { V1: [70, 210, 70, 384], RB: [70, 210, 243, 210], RC: [290, 40, 290, 186] },
    legs: { Q1: { at: [272, 210] } }, wires: { 0: [[[290, 234], [290, 384], [70, 384]]] }, rails: { vcc: [290, 40] }, ground: [[180, 384]], in: [94, 210], out: [290, 168],
    loops: [{ path: [[290, 40], [290, 384]], by: 'RC', still: true }],
  }],
  ['V1 in 0|VCC vcc 0|RS in x|CI x b|R1 vcc b|R2 b 0|RC vcc c|Q1 c b e|RE e 0|CO c out|RL out 0', stage({ rs: true })],
  ['V1 in 0|VCC vcc 0|RS in x|CI x b|R1 vcc b|R2 b 0|RC vcc c|Q1 c b e|RE e 0|CE e 0|CO c out|RL out 0', stage({ rs: true, ce: true })],
  ['V1 in 0|VCC vcc 0|RS in x|CI x b|R1 vcc b|Q1 vcc b e|RE e 0|CO e out|RL out 0', stage({ rs: true, r2: false, follower: true })],
  ['V1 in 0|VCC vcc 0|CI in b|R1 vcc b|R2 b 0|RC vcc c|Q1 c b e|RE e 0|CE e 0|CO c out|RL out 0', stage({ ce: true })],
  ['V1 in 0|VCC vcc 0|CI in b|R1 vcc b|R2 b 0|Q1 vcc b e|RE e 0|CO e out|RL out 0', stage({ follower: true })],
  ['V1 in 0|VDD vdd 0|RD vdd out|M1 out in 0 0', {
    parts: { V1: [80, 210, 80, 384], RD: [290, 40, 290, 186] }, legs: { M1: { at: [272, 210] } },
    wires: { in: [[[80, 210], [243, 210]]], 0: [[[290, 234], [290, 384], [80, 384]]] }, rails: { vdd: [290, 40] }, ground: [[185, 384]], in: [130, 210], out: [290, 168],
    loops: [{ path: [[290, 40], [290, 384]], by: 'RD', still: true }],
  }],
  ['V1 in 0|VDD vdd 0|M1 vdd in out out|RS out 0', {
    parts: { V1: [80, 150, 80, 384], RS: [290, 174, 290, 384] }, legs: { M1: { at: [272, 150] } },
    wires: { in: [[[80, 150], [243, 150]]], vdd: [[[290, 60], [290, 126]]], 0: [[[290, 384], [80, 384]]] }, rails: { vdd: [290, 60] }, ground: [[185, 384]], in: [130, 150], out: [290, 200],
    loops: [{ path: [[290, 60], [290, 384]], by: 'RS', still: true }],
  }],
  ['V1 in 0|VDD vdd 0|VSS vss 0|CI in g|R1 vdd g|R2 g vss|RD vdd d|M1 d g s s|RS s vss|CO d out|RL out 0', {
    view: [620, 440],
    parts: { V1: [50, 210, 50, 330], CI: [50, 210, 200, 210], R1: [250, 48, 250, 210, 'l'], R2: [250, 210, 250, 384, 'l'], RD: [390, 48, 390, 186, 'l'], RS: [390, 234, 390, 384, 'l'], CO: [390, 168, 510, 168], RL: [510, 168, 510, 330] },
    legs: { M1: { at: [372, 210] } }, wires: { g: [[[200, 210], [343, 210]]], vdd: [[[250, 48], [390, 48]]], vss: [[[250, 384], [390, 384]]] },
    rails: { vdd: [320, 48], vss: [320, 384] }, ground: [[50, 330], [510, 330]], in: [76, 210], out: [510, 168],
    loops: [{ path: [[390, 48], [390, 384]], by: 'RD', still: true }],
  }],
  ['V1 tst 0|VEE vee 0|RREF 0 ref|Q3 ref ref e3|Q4 out ref e4|RE1 e3 vee|RE2 e4 vee|RL tst out', {
    view: [520, 440],
    parts: { V1: [440, 40, 440, 200], RREF: [152, 40, 152, 186, 'l'], RE1: [152, 234, 152, 384, 'l'], RE2: [328, 234, 328, 384], RL: [328, 40, 328, 186, 'l'] },
    legs: { Q3: { at: [170, 210], flip: true }, Q4: { at: [310, 210] } },
    wires: { ref: [[[199, 210], [281, 210]], [[240, 210], [240, 172], [152, 172]]], vee: [[[152, 384], [328, 384]]], tst: [[[328, 40], [440, 40]]] },
    rails: { vee: [240, 384] }, ground: [[152, 40, true], [440, 200]], in: [384, 40], out: [328, 176, 'bottom', 392],
    loops: [{ path: [[152, 40], [152, 384]], by: 'RREF', still: true }, { path: [[328, 40], [328, 384]], by: 'RE2', still: true }],
  }],
  ['V1 in cm|VCM cm 0|VCC vcc 0|VEE vee 0|RB1 in b1|RB2 cm b2|RC1 vcc c1|RC2 vcc out|Q1 c1 b1 tail|Q2 out b2 tail|RREF 0 ref|Q3 ref ref e3|Q4 tail ref e4|RE3 e3 vee|RE4 e4 vee', {
    view: [620, 620],
    parts: {
      V1: [60, 176, 60, 266], VCM: [60, 266, 60, 356], RB1: [60, 176, 201, 176], RB2: [520, 176, 399, 176, 'd'], RC1: [248, 40, 248, 152, 'l'], RC2: [352, 40, 352, 152],
      RREF: [142, 304, 142, 414], RE3: [142, 462, 142, 580, 'l'], RE4: [300, 462, 300, 580],
    },
    legs: { Q1: { at: [230, 176] }, Q2: { at: [370, 176], flip: true }, Q3: { at: [160, 438], flip: true }, Q4: { at: [282, 438] } },
    wires: {
      cm: [[[60, 266], [520, 266], [520, 176]]], tail: [[[248, 200], [248, 226], [352, 226], [352, 200]], [[300, 226], [300, 414]]], vcc: [[[248, 40], [352, 40]]],
      ref: [[[189, 438], [253, 438]], [[221, 438], [221, 402], [142, 402]]], vee: [[[142, 580], [300, 580]]],
    },
    rails: { vcc: [300, 40], vee: [221, 580] }, ground: [[60, 356], [142, 304, true]], in: [92, 176], out: [352, 136],
    loops: [{ path: [[248, 40], [248, 226], [300, 226], [300, 580]], by: 'RC1', still: true }, { path: [[352, 40], [352, 226], [300, 226], [300, 580]], by: 'RC2', still: true }],
  }],
  ['V1 in 0|V2 neg 0|VCC vcc 0|VEE vee 0|RB1 in 0|RB2 neg 0|RC1 vcc c1|RC2 vcc out|Q1 c1 in e1|Q2 out neg e2|RE1 e1 tail|RE2 e2 tail|RX tail vee', {
    view: [800, 520],
    parts: {
      V1: [44, 180, 44, 420], RB1: [150, 180, 150, 420], V2: [756, 180, 756, 420], RB2: [650, 180, 650, 420, 'l'], RC1: [348, 40, 348, 156, 'l'], RC2: [452, 40, 452, 156],
      RE1: [348, 204, 348, 320, 'l'], RE2: [452, 204, 452, 320], RX: [400, 320, 400, 460],
    },
    legs: { Q1: { at: [330, 180] }, Q2: { at: [470, 180], flip: true } },
    wires: { in: [[[44, 180], [301, 180]]], neg: [[[756, 180], [499, 180]]], vcc: [[[348, 40], [452, 40]]], tail: [[[348, 320], [452, 320]]], 0: [[[44, 420], [150, 420]], [[650, 420], [756, 420]]] },
    rails: { vcc: [400, 40], vee: [400, 460] }, ground: [[97, 420], [703, 420]], in: [200, 180], out: [452, 140],
    loops: [{ path: [[348, 40], [348, 320], [400, 320], [400, 460]], by: 'RC1', still: true }, { path: [[452, 40], [452, 320], [400, 320], [400, 460]], by: 'RC2', still: true }],
  }],
  ['V1 in 0|VPOS vpos 0|VNEG vneg 0|RI1 in plus|RI2 vpos thr|RI3 thr 0|EU1 out 0 plus thr', {
    view: [580, 420],
    parts: { V1: [50, 150, 50, 330], RI1: [50, 150, 380, 150], RI2: [178, 262, 318, 262], RI3: [318, 262, 318, 384] },
    legs: { EU1: { at: [420, 170], top: '+' } }, wires: { thr: [[[318, 262], [318, 190], [380, 190]]], out: [[[470, 170], [530, 170]]] },
    rails: { vpos: [178, 262] }, ground: [[50, 330], [318, 384]], in: [100, 150], out: [530, 170], loops: [{ path: [[178, 262], [318, 262], [318, 384]], by: 'RI3', still: true, n: 7 }],
  }],
  ['V1 in 0|VPOS vpos 0|VNEG vneg 0|RI in x|CI x inv|RF out inv|EU1 out 0 0 inv', {
    view: [540, 400],
    parts: { V1: [50, 190, 50, 330], RI: [50, 190, 164, 190], CI: [164, 190, 236, 190], RF: [450, 80, 270, 80] },
    legs: { EU1: { at: [370, 210], top: '−' } }, wires: { inv: [[[236, 190], [330, 190]], [[270, 190], [270, 80]]], out: [[[420, 210], [500, 210]], [[450, 210], [450, 80]]], 0: [[[330, 230], [300, 230], [300, 290]]] },
    ground: [[50, 330], [300, 290]], in: [76, 190], out: [500, 210], loops: [{ path: [[50, 190], [270, 190], [270, 80], [450, 80], [450, 210]], by: 'RI', still: true, n: 12 }],
  }],
  ['V1 in 0|RF out inv|RG inv 0|U1 out 0 in inv', {
    view: [520, 430],
    parts: { V1: [60, 150, 60, 330], RF: [450, 270, 290, 270], RG: [290, 270, 290, 390, 'l'] },
    legs: { U1: { at: [370, 170], top: '+' } }, wires: { in: [[[60, 150], [330, 150]]], inv: [[[330, 190], [290, 190], [290, 270]]], out: [[[420, 170], [480, 170]], [[450, 170], [450, 270]]] },
    ground: [[60, 330], [290, 390]], in: [130, 150], out: [480, 170], loops: [{ path: [[450, 170], [450, 270], [290, 270], [290, 390]], by: 'RF', still: true, n: 9 }],
  }],
  ['V1 in 0|R1 in plus|C1 plus 0|RF out inv|RG inv 0|U1 out 0 plus inv', {
    view: [600, 430],
    parts: { V1: [50, 150, 50, 330], R1: [50, 150, 170, 150], C1: [220, 150, 220, 330], RF: [530, 270, 370, 270], RG: [370, 270, 370, 390] },
    legs: { U1: { at: [450, 170], top: '+' } }, wires: { plus: [[[170, 150], [410, 150]]], inv: [[[410, 190], [370, 190], [370, 270]]], out: [[[500, 170], [560, 170]], [[530, 170], [530, 270]]] },
    ground: [[50, 330], [220, 330], [370, 390]], in: [76, 150], out: [560, 170], loops: [{ path: [[530, 170], [530, 270], [370, 270], [370, 390]], by: 'RF', still: true, n: 9 }],
  }],
  ['V1 in 0|VCC vcc 0|RS in b|RC vcc out|Q1 out b 0|CM out b', {
    parts: { V1: [60, 230, 60, 384], RS: [60, 230, 172, 230], RC: [290, 30, 290, 206], CM: [290, 160, 172, 160] },
    legs: { Q1: { at: [272, 230] } }, wires: { b: [[[172, 230], [243, 230]], [[172, 160], [172, 230]]], 0: [[[290, 254], [290, 384], [60, 384]]] },
    rails: { vcc: [290, 30] }, ground: [[180, 384]], in: [86, 230], out: [290, 182], loops: [{ path: [[290, 30], [290, 384]], by: 'RC', still: true }],
  }],
]);

const plan = (elements) => PLANS[elements.map(([n, pins]) => `${n} ${pins.join(' ')}`).join('|')];
const volt = (v) => `${v < 0 ? '−' : '+'}${Math.abs(v)} V`;

// One reading of the netlist as something Paper can draw. Without a plan it shows the server's own schematic.
export function drawing(lab) {
  const p = plan(lab.elements), value = Object.fromEntries(lab.elements.map(([n, , , v]) => [n, v]));
  const pins = Object.fromEntries(lab.elements.map(([n, q]) => [n, q]));
  const now = (n, v) => v?.[n.toLowerCase()] ?? value[n];
  const common = {
    volts: (s) => ({ ...s.n, 0: 0 }), hand: () => 1, notes: {}, general: true,
    range: () => common.lim, lim: [-1, 1], ticks: [0], top: 1,
    fit(sim) { // paper and colors sized for this simulation
      if (!sim) return;
      const all = [...sim.in, ...sim.out], hot = Math.max(1e-6, ...Object.values(sim.nodes || {}).flat().map(Math.abs));
      let lo = Math.min(0, ...all), hi = Math.max(0, ...all);
      const step = [1, 2, 5].flatMap((m) => [-4, -3, -2, -1, 0, 1, 2].map((e) => m * 10 ** e)).sort((a, b) => a - b).find((q) => (hi - lo) / q <= 4.5) || 1;
      const pad = (hi - lo || 1) * 0.12;
      common.ticks = Array.from({ length: 12 }, (_, k) => (k - 6) * step).filter((t) => t >= lo - (hi - lo) * 0.02 && t <= hi + (hi - lo) * 0.02);
      lo -= pad; hi += pad;
      common.lim = [lo, hi]; common.top = hot;
    },
  };
  if (!p) return sketch(lab, common);

  const parts = {}, nets = {}, gates = {}, wire = (net, pts) => (nets[net] ||= []).push(pts);
  for (const [n, [x0, y0, x1, y1, side]] of Object.entries(p.parts)) {
    const len = Math.hypot(x1 - x0, y1 - y0), u = [(x1 - x0) / len, (y1 - y0) / len], m = [(x0 + x1) / 2, (y0 + y1) / 2], up = Math.abs(u[1]) > Math.abs(u[0]);
    const slant = Math.abs(u[0] * u[1]) > 0.05, kind = n[0], zener = String(lab.elements.find((e) => e[0] === n)[2]).startsWith('DZ');
    let half = 33, d = '', size = [84, 84];
    if (kind === 'R') { half = up ? 43.5 : 49; d = `<path d="${up ? zigV(...m) : zigH(...m)}"/>`; size = up ? [52, 104] : [116, 48]; }
    if (kind === 'L') { half = 42; d = `<path d="${coil(...m, up)}"/>`; size = up ? [52, 100] : [100, 48]; }
    if (kind === 'C') { half = up ? 11 : 9; d = up ? `<path d="M${m[0] - 27} ${m[1] - 11}h54M${m[0] - 27} ${m[1] + 11}h54"/>` : `<path d="M${m[0] - 9} ${m[1] - 25}v50M${m[0] + 9} ${m[1] - 25}v50"/>`; size = up ? [76, 56] : [56, 70]; }
    if (kind === 'D') {
      half = 16; size = [58, 58];
      const turn = `translate(${m}) rotate(${(Math.atan2(u[1], u[0]) * 180) / Math.PI})`;
      d = `<path class="gate" transform="${turn}" d="M-16 -17v34l31-17z"/><path transform="${turn}" d="${zener ? 'M7 -24l8 7v34l8 7' : 'M16 -18v36'}"/>`;
    }
    if (kind === 'V' || kind === 'I') {
      const signal = n === lab.source && lab.moving;
      d = `<circle cx="${m[0]}" cy="${m[1]}" r="33"/><path d="${signal ? WAVE[lab.wave || 'sine'](...m) : `M${m[0] - 7} ${m[1] - 12}h14M${m[0]} ${m[1] - 19}v14M${m[0] - 7} ${m[1] + 13}h14`}"/>`;
    }
    const [a, b] = pins[n];
    wire(a, [[x0, y0], [m[0] - u[0] * half, m[1] - u[1] * half]]);
    wire(b, [[m[0] + u[0] * half, m[1] + u[1] * half], [x1, y1]]);
    const off = size[0] / 2 + (kind === 'V' ? 4 : 0), left = side === 'l';
    const text = slant ? [m[0] + (left ? -24 : 24), m[1] + (m[1] < 210 ? -8 : 18), left ? 'end' : 'start']
      : up ? [m[0] + (left ? -off : off), m[1] + 6, left ? 'end' : 'start'] : [m[0], side === 'd' ? m[1] + size[1] / 2 + 18 : m[1] - size[1] / 2 - 5, 'middle'];
    parts[n] = {
      d, at: m, size, text, note: up || slant ? [text[0], text[1] + 28, text[2]] : [m[0], m[1] + size[1] / 2 + 22, 'middle'], // under its own label, where nothing else is written
      label: (v) => (n === lab.source && lab.moving ? (v.frequency ?? lab.hertz) && nice(v.frequency ?? lab.hertz, 'Hz') : kind === 'D' ? (zener ? `${n} 4.7 V` : n) : kind === 'V' ? value[n] && volt(value[n]) : `${n} ${nice(now(n, v), { R: 'Ω', C: 'F', L: 'H' }[kind])}`),
    };
    if (kind === 'D') gates[n] = (q) => (zener ? clamp((q[b] - q[a] - 4.3) / 0.5, 0, 1) : clamp((q[a] - q[b] - 0.42) / 0.3, 0, 1));
  }
  for (const [n, { at: [x, y], flip, top, high }] of Object.entries(p.legs || {})) {
    const kind = n[0] === 'E' ? 'U' : n[0], k = flip ? -1 : 1, q = pins[n];
    if (kind === 'U') {
      parts[n] = { d: `<path d="M${x - 40} ${y - 48}v96l90-48z"/><path stroke-width="2.4" d="M${x - 31} ${y - 20}h12M${x - 31} ${y + 20}h12M${x - 25} ${y + (top === '+' ? -26 : 14)}v12"/>`, at: [x, y], size: [104, 112], text: top === '+' ? [x + 12, y - 42, 'start'] : [x + 6, y + 54, 'start'], label: () => 'Op-amp' };
      continue;
    }
    parts[n] = kind === 'Q'
      ? { d: `<g transform="translate(${x} ${y}) scale(${k} 1)"><circle r="36"/><path class="gate" d="M-19 -22v44" stroke-width="7"/><path d="M-29 0h10M-19 -10l37-14M-19 10l37 14"/><path class="solid" d="M14 27l-13-1 5-10z"/></g>` }
      : { d: `<g transform="translate(${x} ${y}) scale(${k} 1)"><circle r="36"/><path d="M-29 0h7M-22 -18v36"/><path class="gate" d="M-13 -21v42" stroke-width="6"/><path d="M-13 -14h31v-10M-13 14h31v10M-13 0h22"/><path class="solid" d="M-11 0l11-6v12z"/></g>` };
    Object.assign(parts[n], { at: [x, y], size: [84, 84], text: [x + (flip ? -40 : 40), y + (high ? -22 : 36), flip ? 'end' : 'start'], note: [x + (flip ? -44 : 44), y, flip ? 'end' : 'start'], label: () => n });
    gates[n] = kind === 'Q' ? (v) => clamp((v[q[1]] - v[q[2]] - 0.55) / 0.2, 0, 1) : (v) => clamp((v[q[1]] - v[q[2]] - 1.8) / 2, 0, 1);
  }
  for (const [net, list] of Object.entries(p.wires || {})) list.forEach((w) => wire(net, w));
  (p.ground || []).forEach((g, k) => { parts[`gnd${k}`] = { d: `<path d="${earth(g)}"/>` }; });
  for (const [net, [x, y]] of Object.entries(p.rails || {})) {
    const supply = lab.elements.find(([n, q]) => n[0] === 'V' && q[0] === net), v = supply ? supply[3] : 0;
    parts[supply?.[0] || net] = { d: `<path d="M${x - 17} ${y}h34"/>`, at: [x, y], size: [70, 40], text: [x, y + (v < 0 ? 24 : -11), 'middle'], label: () => volt(v) };
  }
  // moving charge: the current of a resistor or diode, compared with the most it carries
  const loops = (p.loops || []).map(({ path, by, still, n, small }) => {
    const [a, b] = pins[by], r = by[0] === 'R';
    return { path, n: n || (still ? 9 : 16), small, flow: (s, v) => {
      if (!s.n) return 0;
      if (!r) return gates[by](s.n) * 0.9;
      const most = common.most?.[by] || 1;
      return ((s.n[a] ?? 0) - (s.n[b] ?? 0)) / now(by, v) / most;
    }, by, a, b };
  });
  const fit = common.fit;
  common.fit = (sim, v) => { if (!sim) return; fit(sim); common.most = Object.fromEntries(loops.filter((l) => l.by[0] === 'R').map((l) => { const x = sim.nodes[l.a] || [0], y = sim.nodes[l.b] || [0]; return [l.by, Math.max(1e-9, ...x.map((q, k) => Math.abs(q - (y[k] ?? 0)))) / now(l.by, v)]; })); };
  const [ox, oy, side = 'top', by] = p.out, tr = Object.keys(p.legs || {})[0]?.[0], [w] = p.view || [460, 420];
  return Object.assign(common, {
    view: p.view || [460, 420], nets, parts, loops,
    nodes: { out: [ox, oy], ...(p.in ? { in: p.in } : {}) },
    leads: { ...(p.in ? { in: { from: p.in, side: 'bottom' } } : {}), out: { from: [ox, oy], side, by: by || ((tr === 'Q' || tr === 'M') && ox < w - 120 ? w - 26 : undefined) } },
    gates: (s) => (s.n ? Object.fromEntries(Object.entries(gates).map(([n, f]) => [n, f({ 0: 0, ...s.n })])) : {}),
  });
}

function sketch(lab, common) { // an imported circuit: the server's schematic, without colored wires
  const box = /viewBox="([\d.\s-]+)"/.exec(lab.svg || '')?.[1].split(/\s+/).map(Number) || [0, 0, 460, 420];
  return Object.assign(common, { view: [box[2], box[3]], svg: lab.svg, nets: {}, parts: {}, loops: [], nodes: {}, leads: {}, gates: () => ({}) });
}

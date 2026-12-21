// The formulas, with the student's own numbers in them, next to what ngspice says.

const n = (v, d = 3) => String(+Number(v).toPrecision(d));
const mi = (s) => `<mi>${s}</mi>`, mn = (s) => `<mn>${s}</mn>`, mo = (s) => `<mo>${s}</mo>`, mt = (s) => `<mtext>${s}</mtext>`;
const sub = (a, b) => `<msub><mi>${a}</mi><mtext>${b}</mtext></msub>`;
const frac = (a, b) => `<mfrac><mrow>${a}</mrow><mrow>${b}</mrow></mfrac>`;
const sq = (a) => `<msup><mrow><mo>(</mo>${a}<mo>)</mo></mrow><mn>2</mn></msup>`;
const eq = (...a) => `<math display="block"><mrow>${a.join('')}</mrow></math>`;

export function math(key, v, f) {
  if (key === 'rc-lowpass') {
    const C = 1e-7, x = 2 * Math.PI * v.f * v.r * C, out = 2 / Math.sqrt(1 + x * x), fc = 1 / (2 * Math.PI * v.r * C);
    return [
      { title: 'How much gets through', lines: [
        eq(sub('V', 'out'), mo('='), frac(sub('V', 'in'), `<msqrt>${mn(1)}${mo('+')}${sq(mn(2) + mi('π') + mi('f') + sub('R', '1') + sub('C', '1'))}</msqrt>`)),
        eq(sub('V', 'out'), mo('='), frac(`${mn('2.00')}${mt(' V')}`, `<msqrt>${mn(1)}${mo('+')}${sq(mn(n(x)))}</msqrt>`), mo('='), mn(n(out)), mt(' Vpp'))],
      formula: `${n(out)} Vpp`, sim: `${n(f.output_vpp)} Vpp` },
      { title: 'Where it starts to shrink', lines: [
        eq(sub('f', 'c'), mo('='), frac(mn(1), mn(2) + mi('π') + sub('R', '1') + sub('C', '1')), mo('='), mn(n(fc)), mt(' Hz'))],
      note: 'At this frequency the output is 0.707 of the input.' },
      { title: 'How late it arrives', lines: [
        eq(mi('φ'), mo('='), mo('−'), mi('arctan'), mo('('), mn(n(x)), mo(')'), mo('='), mn(n((-Math.atan(x) * 180) / Math.PI)), mt('°'))],
      formula: `${n((-Math.atan(x) * 180) / Math.PI)}°`, sim: `${n(f.phase_deg)}°` },
    ];
  }
  if (key === 'diode-halfwave') {
    return [
      { title: 'While the diode conducts', lines: [
        eq(sub('V', 'out'), mo('='), sub('V', 'in'), mo('−'), sub('V', 'D')),
        eq(sub('V', 'peak'), mo('='), mn(n(f.input_peak)), mo('−'), mn(n(f.diode_drop)), mo('='), mn(n(f.output_peak)), mt(' V'))],
      note: `The drop of ${n(f.diode_drop)} V comes from ngspice. Textbooks round it to 0.7 V.` },
      { title: 'While it blocks', lines: [eq(sub('I', 'D'), mo('≈'), mn(0), mo('⇒'), sub('V', 'out'), mo('≈'), mn(0))] },
      { title: 'Peak current', lines: [
        eq(sub('I', 'peak'), mo('='), frac(sub('V', 'peak'), sub('R', '1')), mo('='), frac(`${mn(n(f.output_peak))}${mt(' V')}`, `${mn(n(v.r))}${mt(' Ω')}`), mo('='), mn(n(f.peak_current_ma)), mt(' mA'))],
      formula: `${n((f.output_peak / v.r) * 1000)} mA`, sim: `${n(f.peak_current_ma)} mA` },
    ];
  }
  if (key === 'bridge-reservoir') {
    const load = f.output_mean / v.rl;
    return [
      { title: 'The highest point', lines: [
        eq(sub('V', 'peak'), mo('='), sub('V', 'in'), mo('−'), mn(2), sub('V', 'D'), mo('='), mn(9), mo('−'), mn(n(f.two_diode_drops)), mo('='), mn(n(f.output_peak)), mt(' V'))],
      note: 'The current passes two diodes on every trip. The drop comes from ngspice.' },
      { title: 'What the load takes', lines: [
        eq(sub('I', 'L'), mo('='), frac(sub('V', 'mean'), sub('R', 'L')), mo('='), frac(`${mn(n(f.output_mean))}${mt(' V')}`, `${mn(n(v.rl))}${mt(' Ω')}`), mo('='), mn(n(load * 1000)), mt(' mA'))],
      formula: `${n(load * 1000)} mA`, sim: `${n(f.load_current_ma)} mA` },
      { title: 'A quick estimate of the ripple', lines: [
        eq(sub('V', 'ripple'), mo('≈'), frac(sub('I', 'L'), mn(2) + mi('f') + sub('C', '1')), mo('='), mn(n(load / (100 * v.c))), mt(' V'))],
      note: `ngspice says ${n(f.output_vpp)} V. The estimate is higher, because it pretends the tank drains for the whole half cycle.` },
    ];
  }
  if (key === 'opamp-integrator') {
    const tau = v.rf * 1e-7, half = 0.5 / v.f, vpp = 4 * (v.rf / 1000) * Math.tanh(half / (2 * tau));
    return [
      { title: 'A steady current', lines: [
        eq(sub('I', 'in'), mo('='), frac(sub('V', 'in'), sub('R', 'I')), mo('='), frac(`${mn(2)}${mt(' V')}`, `${mn(1000)}${mt(' Ω')}`), mo('='), mn(2), mt(' mA'))],
      note: 'It works because the other end of RI sits at zero volts.' },
      { title: 'It adds up on CF', lines: [
        eq(sub('V', 'out'), mo('='), mo('−'), frac(mn(1), sub('R', 'I') + sub('C', 'F')), mo('∫'), sub('V', 'in'), mi('d'), mi('t'))] },
      { title: 'With the leak through RF', lines: [
        eq(sub('V', 'pp'), mo('='), mn(2), sub('V', 'in'), frac(sub('R', 'F'), sub('R', 'I')), mi('tanh'), mo('('), frac(mi('T'), mn(4) + sub('R', 'F') + sub('C', 'F')), mo(')'))],
      formula: `${n(vpp)} Vpp`, sim: `${n(f.output_vpp)} Vpp`, note: 'Here Vin is the 2 V peak of the square wave, so it swings 4 V.' },
    ];
  }
  const vb = (10 * v.r2) / (220000 + v.r2);
  return [
    { title: 'The base, if it took no current', lines: [
      eq(sub('V', 'B'), mo('≈'), sub('V', 'CC'), frac(sub('R', '2'), sub('R', '1') + mo('+') + sub('R', '2')), mo('='), mn(n(vb)), mt(' V'))],
    formula: `${n(vb)} V`, sim: `${n(f.base_v)} V`, note: 'The simulated base sits lower, because the transistor does take a little current.' },
    { title: 'The current through RC', lines: [
      eq(sub('I', 'C'), mo('='), frac(sub('V', 'CC') + mo('−') + sub('V', 'C'), sub('R', 'C')), mo('='), frac(mn(10) + mo('−') + mn(n(f.collector_v)), `${mn(n(v.rc))}${mt(' Ω')}`), mo('='), mn(n(((10 - f.collector_v) / v.rc) * 1000)), mt(' mA'))] },
    { title: 'Two voltages people mix up', lines: [
      eq(sub('V', 'CE'), mo('='), sub('V', 'C'), mo('−'), sub('V', 'E'), mo('='), mn(n(f.collector_v)), mo('−'), mn(n(f.emitter_v)), mo('='), mn(n(f.vce)), mt(' V'))],
    note: 'The lab asks for the collector to ground, not to the emitter.' },
  ];
}

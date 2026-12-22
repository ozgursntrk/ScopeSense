#!/usr/bin/env node
'use strict';
/* The student app in a real Chrome, on a fresh database, with real clicks and no network.

     node tools/test_bench.js [--shots DIR] [--only REGEX]

   Needs: Playwright on NODE_PATH, Chrome, Python with the requirements, ngspice.
   CHROME_PATH, SCOPE_PYTHON and NGSPICE override where they are found. */

const { chromium } = require('playwright');
const { spawn, spawnSync } = require('node:child_process');
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');

const ROOT = path.resolve(__dirname, '..'), WIN = process.platform === 'win32', PORT = 8941;
const local = path.join(os.homedir(), 'AppData/Local/ScopeSense');
const python = process.env.SCOPE_PYTHON || (WIN ? path.join(local, 'venv/Scripts/python.exe') : 'python3');
const chrome = process.env.CHROME_PATH || (WIN ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : '/usr/bin/google-chrome');
const shots = process.argv.includes('--shots') ? process.argv[process.argv.indexOf('--shots') + 1] : '';
const only = process.argv.includes('--only') ? new RegExp(process.argv[process.argv.indexOf('--only') + 1], 'i') : null;
const home = fs.mkdtempSync(path.join(os.tmpdir(), 'bench-'));
const env = { ...process.env, SCOPE_HOME: home, SCOPE_LIVE_STATIC: '1', ENABLE_GEMINI: '0', ENABLE_AZURE: '0', TUTOR_LOCAL_MODEL: '0' };
if (!env.NGSPICE && WIN) env.NGSPICE = path.join(local, 'ngspice_fftw.exe');
const KEYS = ['rc-lowpass', 'diode-halfwave', 'bridge-reservoir', 'bjt-bias', 'opamp-integrator'];
let failed = 0, caption = async () => '';

const ok = (cond, text) => { if (!cond) throw Error(text); };
async function check(name, run) {
  if (only && !only.test(name) && !/password/.test(name)) return;
  const t = Date.now();
  try { await run(); console.log(`ok    ${name}  (${((Date.now() - t) / 1000).toFixed(1)} s)`); } catch (e) { failed++; console.log(`FAIL  ${name}\n      ${e.message.split('\n')[0]}\n      The tutor says: ${await caption().catch(() => '')}`); }
}

(async () => {
  for (const args of [['migrate', '--noinput'], ['demo'], ['manuals']]) {
    const r = spawnSync(python, ['manage.py', ...args], { cwd: ROOT, env, encoding: 'utf8' });
    if (r.status) { console.error(r.stderr || r.error); process.exit(2); }
  }
  const server = spawn(python, ['manage.py', 'runserver', `127.0.0.1:${PORT}`, '--noreload'], { cwd: ROOT, env, stdio: 'ignore' });
  const url = `http://127.0.0.1:${PORT}/`;
  for (let k = 0; k < 60; k++) { try { await fetch(url); break; } catch { await new Promise((r) => setTimeout(r, 250)); } }
  const browser = await chromium.launch({ executablePath: chrome, args: ['--no-proxy-server', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', ...(WIN ? [] : ['--no-sandbox'])] });
  const page = await (await browser.newContext({ viewport: { width: 1366, height: 768 } })).newPage();
  const trouble = [], outside = [];
  page.on('pageerror', (e) => trouble.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error') trouble.push(m.text()); });
  page.on('response', (r) => { if (r.status() >= 500) trouble.push(`${r.status()} ${r.url()} ${r.request().postData()?.slice(0, 200)}`); });
  page.on('request', (r) => { if (!/^(http:\/\/127\.0\.0\.1|blob:|data:)/.test(r.url())) outside.push(r.url()); });
  const said = () => page.locator('#tutor .say').innerText();
  const head = () => page.locator('.head').innerText();
  caption = said;
  const until = (re, ms = 9000) => page.waitForFunction((s) => new RegExp(s, 'i').test(document.querySelector('#tutor .say').innerText), re.source, { timeout: ms });
  const ask = async (t) => { await page.fill('.reply input', t); await page.keyboard.press('Enter'); };
  const go = async (h) => { // lab/number/page, or the short name of a taught circuit
    const [lab, second, third] = h.split('/'), taught = KEYS.includes(lab), mode = taught ? second : third;
    await page.goto(`${url}#/${h}`);
    await page.waitForFunction(([key, m, at]) => { const l = document.querySelector('.lab'); return l && (!m || l.dataset.mode === m) && (key ? l.dataset.key === key : location.hash.startsWith(at)) && !document.querySelector('.desk[aria-busy]'); }, [taught ? lab : '', mode, `#/${lab}/${second || 1}`]);
    await page.waitForTimeout(500);
  };
  const read = async (i, v) => { await page.fill(`#read${i}`, v); await page.locator('.rows li').nth(i).locator('button').click(); };
  const signIn = async (name) => { await page.waitForSelector('.signin form'); await page.fill('[name=username]', name); await page.fill('[name=password]', 'Scope471!'); await page.click('button[type=submit]'); };
  const signOut = async () => { await page.click('.menu summary'); await page.locator('.menu button', { hasText: 'Sign out' }).click(); await page.waitForSelector('.signin form'); };
  const snap = async (n) => { if (shots) { fs.mkdirSync(shots, { recursive: true }); await page.screenshot({ path: path.join(shots, `${n}.png`) }); } };
  const count = async () => { const r = spawnSync(python, ['manage.py', 'shell', '-c', 'from lab.models import Measurement; print("n", Measurement.objects.count())'], { cwd: ROOT, env, encoding: 'utf8' }); return Number(/n (\d+)/.exec(r.stdout)[1]); };

  await check('a wrong password is explained, the right one opens every lab', async () => {
    await page.goto(url);
    await page.fill('[name=password]', 'nope');
    await page.click('button[type=submit]');
    await page.waitForFunction(() => document.querySelector('.wrong').textContent);
    await page.fill('[name=password]', 'Scope471!');
    await page.click('button[type=submit]');
    await page.waitForSelector('.shelf');
    ok(await page.locator('.home h2').allInnerTexts().then((t) => /^Study/.test(t[0]) && /^Exam/.test(t[1]) && /^Practice/.test(t[2])), 'Study, Exam and Practice are not all on the first screen');
    ok(await page.locator('.shelf').count() === 11 && await page.locator('.runs a').count() === 37, 'expected 11 labs with 37 circuits');
    ok(await page.locator('.sessions a').count() === 3, 'three sessions should be suggested');
    trouble.length = 0; // the refused sign-in logs one 401 or 400
    await page.click('[aria-label="Turn the voice off"]');
    await snap('home');
  });

  await check('every circuit of every lab opens on its first page', async () => {
    const links = await page.locator('.runs a').evaluateAll((a) => a.map((n) => n.getAttribute('href').slice(2)));
    for (const link of links) { await go(link); ok(await page.locator('.parts .part').count() > 2, `${link} has no drawing`); }
    await page.goto(`${url}#/`);
    await page.waitForSelector('.shelf');
  });

  await check('a circuit without a lesson: sliders, questions, scope, and the number goes into the readings', async () => {
    await go('a2/4/try');
    await ask('double RL');
    await until(/RL at 2\.4 k.*4\.7/);
    await ask('why?');
    await until(/zener takes/);
    await go('a2/1/scope');
    await ask('measure the output');
    await until(/swings 7\.7\d volts/, 40000);
    await page.locator('.chips button', { hasText: 'Write 7.7' }).click();
    await page.waitForSelector('.lab[data-mode=measure]');
    await page.waitForFunction(() => /^7\.7/.test(document.querySelector('#read0')?.value));
    await page.keyboard.press('Enter');
    await page.waitForSelector('.rows li[data-state=right]');
  });

  await check('type readings, get them checked, with the usual mix-ups named', async () => {
    const before = await count();
    await go('a2/4/measure');
    await read(0, '4.65');
    await page.waitForSelector('.rows li:nth-child(1)[data-state=right]');
    await read(1, '0.19');
    await until(/half of the swing/);
    await read(2, '36');
    await until(/ten times off/);
    ok(await page.locator('.score').innerText() === '1 of 6 right', await page.locator('.score').innerText());
    await page.click('[data-do=expected]');
    ok(await page.locator('.rows li[data-expected]').count() === 6, 'the expected values are missing');
    await snap('measure');
    ok(await count() === before + 3, 'the readings were not saved');
    await go('a2/4/try'); await go('a2/4/measure');
    ok(await page.inputValue('#read0') === '4.65', 'the reading is gone after a visit elsewhere');
  });

  await check('prelab: a wrong answer, two hints, the right answer', async () => {
    await go('a2/4/prelab');
    ok(!(await page.locator('[data-hint]').isVisible()), 'a hint before the first try');
    await page.fill('#q0', '0.036'); await page.keyboard.press('Enter');
    await page.locator('[data-hint]', { hasText: /^Hint$/ }).click();
    await page.locator('[data-hint]', { hasText: 'Another hint' }).click();
    await page.locator('[data-hint]', { hasText: 'Show the solution' }).waitFor();
    await page.fill('#q0', '15m'); await page.keyboard.press('Enter');
    await page.waitForSelector('.questions li[data-state=right]');
    await snap('prelab');
  });

  await check('one report for the whole lab', async () => {
    await go('a2/4/report');
    await page.fill('#notes', 'At 330 ohms the load takes all the current, so the zener stops.');
    const [file] = await Promise.all([page.waitForEvent('download'), page.click('[data-do=pdf]')]);
    ok(/Rectifiers and regulators\.pdf/.test(file.suggestedFilename()), file.suggestedFilename());
    ok(fs.statSync(await file.path()).size > 20000, 'the report is empty');
    await snap('report');
  });

  await check('the tutor opens a lab from the home screen, or from another circuit, and starts teaching', async () => {
    await page.goto(`${url}#/`); await page.waitForSelector('.shelf'); await page.waitForTimeout(700);
    await ask('teach me how a diode works');
    await page.waitForSelector('.lab[data-key="diode-halfwave"]');
    await until(/a diode, a resistor/);
    await go('a2/4/try');
    await ask('teach me the RC filter');
    await page.waitForSelector('.lab[data-key="rc-lowpass"]');
    await until(/resistor/);
    await page.goto(`${url}#/`); await page.waitForSelector('.shelf'); // leaves the lesson
  });

  for (const key of KEYS) {
    await check(`${key}: the whole lesson plays, asks, and ends`, async () => {
      await go(`${key}/study`);
      await page.click('[data-play]');
      const right = { 'rc-lowpass': 'It shrinks', 'diode-halfwave': 'A little below 5 V', 'bjt-bias': 'It falls', 'bridge-reservoir': 'It grows', 'opamp-integrator': 'They shrink' }[key];
      await page.locator('.chips button', { hasText: right }).click({ timeout: 45000 });
      await until(/exactly|yes|right/);
      await page.locator('.chips button', { hasText: 'Next step' }).waitFor({ timeout: 45000 });
      await snap(`${key}-lesson-end`);
    });
  }

  await check('Study starts with your own mistake and walks to the end', async () => {
    const track = () => page.locator('.track').innerText().then((t) => t.replace(/\s+/g, ' ').trim()), next = () => page.locator('.part .main').click();
    await page.goto(`${url}#/`); await page.waitForSelector('.sessions');
    const first = page.locator('.sessions a').first();
    ok(/You typed 0\.19/.test(await first.innerText()), await first.innerText());
    await snap('home-study');
    await first.click();
    await page.waitForSelector('.fix');
    ok(await track() === 'Fix Watch Predict Explain Alone', await track());
    await until(/you typed 0\.19.*half of the swing/);
    await page.fill('#fixed', '0.38'); await page.keyboard.press('Enter');
    await until(/that one is fixed/);
    await page.locator('.chips button', { hasText: 'Next step' }).click();
    await page.waitForSelector('.deck');
    await page.click('[data-step=predict]');
    await until(/down to 100 ohms/);
    await page.waitForSelector('.round');
    const paper = await page.locator('.sheet').boundingBox(), x0 = await page.evaluate(() => parseFloat(getComputedStyle(document.querySelector('.stage')).getPropertyValue('--x0'))), x1 = paper.width - 84;
    await page.mouse.move(paper.x + x0 + 4, paper.y + 200); await page.mouse.down();
    for (let k = 1; k <= 40; k++) await page.mouse.move(paper.x + x0 + 4 + ((x1 - x0 - 8) * k) / 40, paper.y + 200);
    await page.mouse.up();
    await page.click('[data-show]');
    await until(/only a divider is left/);
    await page.waitForTimeout(1400); await snap('study-predict');
    await next();
    await until(/why can.t the zener stop that/);
    await ask('the load takes all the current that R1 can deliver'); // typed to the tutor instead of the box
    await page.waitForFunction(() => document.querySelectorAll('.ideas .yes').length === 1);
    await page.fill('.oral textarea', 'The load takes all the current from R1, so no current is left for the zener.');
    await page.click('.oral .main');
    await page.waitForFunction(() => document.querySelectorAll('.ideas .yes').length === 2);
    await page.locator('.chips button', { hasText: 'Next step' }).click();
    await page.waitForSelector('.alone .task');
    ok(await page.locator('.head').innerText().then((t) => !/\d/.test(t)), 'the paper gives the answer away');
    await ask('can you tell me the answer?');
    await until(/this one is yours/);
    await page.fill('.alone input', '18'); await page.keyboard.press('Enter');
    await until(/one more try/);
    await page.fill('.alone input', '8.8'); await page.keyboard.press('Enter');
    await until(/8\.85 milliamps/);
    await snap('study-alone');
    await next();
    await page.waitForSelector('.recap');
    ok(await page.locator('.recap .yes').count() === 3, await page.locator('.recap').innerText());
    await snap('study-end');
  });

  await check('Study on a steady circuit asks with choices, and a lesson of the course plays', async () => {
    await go('a3/1/study');
    await page.click('[data-step=predict]');
    await page.locator('.choose button', { hasText: 'saturates' }).click();
    await until(/fully open/);
    ok(await page.locator('.choose .right').count() === 1, 'the right choice is not marked');
    await ask('quiz me');
    await until(/how does RE keep/);
    await go('a5/1/study');
    await page.click('[data-play]');
    await page.locator('.chips button', { hasText: 'Further down' }).click({ timeout: 60000 });
    await until(/same current loses more voltage/);
    await page.locator('.chips button', { hasText: 'Next step' }).waitFor({ timeout: 45000 });
  });

  await check('two voices: the podcast version runs', async () => {
    await go('bjt-bias/study');
    await page.click('[data-step=lesson]');
    await page.click('[data-level=podcast]');
    await page.waitForFunction(() => document.querySelector('.did .who')?.textContent === 'Leo', null, { timeout: 15000 });
    await snap('podcast');
    await page.click('[data-level=simple]');
  });

  await check('cutting in pauses the lesson and offers the way back', async () => {
    await go('rc-lowpass/study');
    await page.click('[data-step=lesson]');
    await page.click('[data-play]');
    await until(/bucket/, 15000);
    await ask('why is the output late?');
    await until(/time to charge/);
    await page.locator('.chips button', { hasText: 'Back to the lesson' }).click({ timeout: 12000 });
    await until(/bucket/);
  });

  await check('orders change the circuit and show the steps', async () => {
    await go('rc-lowpass/try');
    await ask('double the resistor');
    await until(/1\.25 Vpp/);
    await page.waitForFunction(() => /1\.25/.test(document.querySelector('.head').innerText));
    ok(/ngspice/.test(await page.locator('.did').innerText()), 'no visible step');
    await ask('find the resistor for a cutoff of 500 Hz');
    await until(/499|500|501/);
    await ask('reset');
    await page.waitForFunction(() => /1\.69/.test(document.querySelector('.head').innerText));
  });

  await check('a slider runs a real simulation', async () => {
    const s = page.locator('.tray [data-param=f] input');
    await s.focus();
    for (let k = 0; k < 6; k++) await page.keyboard.press('PageDown');
    await page.waitForFunction(() => parseFloat(document.querySelector('.head b').innerText) > 1.85);
  });

  await check('your hand is the signal: slow passes, fast shrinks', async () => {
    await go('rc-lowpass/try');
    await page.click('[data-source=hand]');
    const box = await page.locator('.stage').boundingBox(), mid = box.y + box.height / 2 - 3;
    const move = async (hz, seconds) => { const t0 = Date.now(); while (Date.now() - t0 < seconds * 1000) await page.mouse.move(900, mid + 130 * Math.sin((2 * Math.PI * hz * (Date.now() - t0)) / 1000)); return parseFloat(await page.locator('.head b').innerText()); };
    const slow = await move(0.4, 4.5), fast = await move(3.5, 3);
    await snap('hand');
    ok(slow > 85 && fast < 62, `slow ${slow}%, fast ${fast}%`);
  });

  await check('a diode refuses to follow the hand below zero', async () => {
    await go('diode-halfwave/try');
    await page.click('[data-source=hand]');
    const box = await page.locator('.stage').boundingBox();
    await page.mouse.move(900, box.y + box.height - 60, { steps: 8 });
    await page.waitForTimeout(600);
    ok(/0\.00 V/.test(await head()), await head());
  });

  await check('the reservoir drains when the hand stops, the integrator keeps adding', async () => {
    await go('bridge-reservoir/try');
    await page.click('[data-source=hand]');
    const box = await page.locator('.stage').boundingBox(), mid = box.y + box.height / 2 - 3, volts = async () => Math.abs(parseFloat((await page.locator('.head b').innerText()).replace('−', '-')));
    await page.mouse.move(900, mid - 200, { steps: 4 });
    await page.waitForTimeout(700);
    const full = await volts();
    await page.mouse.move(900, mid, { steps: 3 });
    await page.waitForTimeout(1500);
    const drained = await volts();
    ok(full > 5 && drained > 0.2 && drained < 0.8 * full, `full ${full}, drained ${drained}`);
    await go('opamp-integrator/try');
    await page.click('[data-source=hand]');
    await page.mouse.move(900, mid - 60, { steps: 3 });
    await page.waitForTimeout(500);
    const soon = await volts();
    await page.waitForTimeout(1500);
    ok(await volts() > soon + 0.5, 'the output did not keep growing');
    await snap('integrator-hand');
  });

  await check('draw a guess: a wrong one is named, a right one is praised', async () => {
    await go('rc-lowpass/play');
    await page.click('[data-guess]');
    await page.waitForSelector('.round');
    await page.waitForTimeout(500);
    const draw = async (f) => {
      const a = await page.evaluate(() => { const r = document.querySelector('.paper').getBoundingClientRect(), x = document.querySelector('.paper').parentElement.style.getPropertyValue('--x0'); return { x0: r.left + parseFloat(x), x1: r.right - 84, top: r.top + 52, bottom: r.bottom - 58 }; });
      const y = (v) => a.bottom - ((v + 1.25) / 2.5) * (a.bottom - a.top);
      for (let k = 0; k <= 90; k++) { await page.mouse.move(a.x0 + ((a.x1 - a.x0 - 1) * k) / 90, y(f(k / 45))); if (!k) await page.mouse.down(); }
      await page.mouse.up();
      await page.click('[data-show]');
    };
    await draw((t) => Math.sin(2 * Math.PI * t));
    await until(/not that big/);
    await page.waitForTimeout(1500);
    await snap('guess');
    await page.locator('.chips button', { hasText: 'Try this one again' }).click();
    await until(/three times faster/);
    await page.waitForTimeout(300);
    await draw((t) => 0.469 * Math.sin(2 * Math.PI * t - 1.083));
    await until(/spot on|very close/);
    await page.locator('.round .main').click();
    await until(/almost five times bigger/);
    await page.locator('.chips button', { hasText: 'Leave' }).click();
    await page.waitForFunction(() => /1\.69/.test(document.querySelector('.head').innerText));
  });

  await check('find the fault: measure twice, accuse, and learn if it was proof', async () => {
    for (const key of KEYS) {
      await go(`${key}/play`);
      await page.click('[data-fault]');
      await page.waitForSelector('.hunt');
      await page.locator('[data-suspect]').first().click();
      await until(/measure first/);
      await page.click('[data-pin=out]');
      await until(/^(collector|output)/);
      await page.click(key === 'bjt-bias' ? '[data-at=e]' : '[data-at=i]');
      await until(/^(current|load|emitter)/);
      ok(await page.locator('[data-at]:disabled').count() === 1, 'a third measurement is still possible');
      await page.waitForTimeout(700);
      await snap(`${key}-fault`);
      await page.locator('[data-suspect]').first().click();
      await until(/case closed|lucky|could have been|not this one/);
      ok(await page.locator('.hunt .right').count() === 1, 'the answer is not shown');
      await page.locator('.chips button', { hasText: 'Done' }).click();
      await page.waitForSelector('.play');
      ok(await page.locator('.pin').count() === 0, 'pins stay behind');
    }
  });

  const screen = () => page.getAttribute('.tube', 'aria-label');
  const seen = (re, ms = 40000) => page.waitForFunction((s) => new RegExp(s).test(document.querySelector('.tube')?.getAttribute('aria-label') || ''), re.source, { timeout: ms });

  await check('the tutor sets up the scope and measures the delay with cursors', async () => {
    await go('rc-lowpass/scope');
    await seen(/Not triggered/);
    await snap('scope-power-on');
    await page.locator('.chips button', { hasText: 'Set it up for me' }).click();
    await until(/a picture you can measure/, 40000);
    ok(/500 mV per division.*200 µs per division. Triggered/.test(await screen()), await screen());
    await page.click('[data-wire]');
    await page.locator('.measures button', { hasText: 'The delay' }).click();
    await until(/89.* microseconds late/, 40000);
    ok(/ΔT 89/.test(await screen()), await screen());
    ok(/^:\w+/.test(await page.locator('.wire code').innerText()), 'no command shown');
    await snap('scope-delay');
  });

  await check('the student turns the same knobs, by hand and by voice', async () => {
    await go('rc-lowpass/scope');
    await page.click('[data-auto]');
    await until(/a picture you can measure/, 40000);
    await page.locator('.measures button', { hasText: 'The delay' }).click();
    await until(/microseconds late/, 40000);
    await page.focus('[data-at=v2]');
    await page.keyboard.press('ArrowUp');
    await seen(/Channel 2, 200 mV per division/);
    await page.focus('.tube');
    const was = await screen();
    for (let k = 0; k < 4; k++) await page.keyboard.press('ArrowRight');
    ok(await screen() !== was, 'the cursor did not move');
    await ask('set channel 2 to 1 volt per division');
    await seen(/Channel 2, 1 V per division/);
    await ask('what does the trigger do?');
    await until(/when to start drawing/);
    ok(await page.getAttribute('.hand', 'data-at') === 'level', 'the tutor points somewhere else');
    await ask('double the resistor');
    await until(/1\.25 Vpp/);
    await ask('measure the output');
    await until(/output is 1\.2[45] volts/, 40000);
  });

  await check('zooming in on the ripple fails first, then AC coupling saves it', async () => {
    await go('bridge-reservoir/study');
    await ask('measure the ripple');
    await until(/now it is gone/, 30000);
    await until(/ripple is 1\.86 volts/, 30000);
    await snap('scope-ripple');
  });

  await check('a messed up scope can be repaired in three rounds', async () => {
    await go('diode-halfwave/scope');
    await page.click('[data-fix]');
    for (let round = 0; round < 3; round++) {
      await page.waitForSelector('[data-hint]');
      await page.waitForTimeout(1600);
      if (!round) await snap('scope-puzzle');
      for (let step = 0; step < 4 && !(await page.locator('.round .main').count()); step++) {
        const done = () => page.locator('.round .main').count();
        for (let k = 0; k < 6 && !(await page.locator('.hand:visible').count()) && !(await done()); k++) { await page.click('[data-hint]', { timeout: 1500 }).catch(() => {}); await page.waitForTimeout(300); }
        if (await done()) break; // the last fix was accepted while we were asking
        const at = await page.getAttribute('.hand', 'data-at'), before = await page.locator('.round b').innerText();
        if (/^(c|x|on)\d/.test(at)) await page.click(`[data-toggle=${at}]`);
        else {
          const wrong = await said();
          await page.focus(`[data-at=${at}]`);
          const less = /fewer|less/.test(wrong), knob = /^[vt]/.test(at), note = await page.locator('.round b').innerText();
          const moved = async () => await page.locator('.round .main').count() > 0 || await page.locator('.round b').innerText() !== note;
          for (const key of knob ? [less ? 'ArrowUp' : 'ArrowDown'] : ['ArrowDown', 'ArrowUp']) {
            for (let k = 0; k < (knob ? 9 : key === 'ArrowUp' ? 120 : 60) && !(await moved()); k++) {
              await page.keyboard.press(key);
              if (knob || k % 8 === 7) await page.waitForTimeout(420);
            }
          }
        }
        for (let k = 0; k < 8 && !(await done()) && await page.locator('.round b').innerText() === before; k++) await page.waitForTimeout(250);
      }
      ok(/Fixed with/.test(await page.locator('.round b').innerText()), `round ${round + 1} is not solved`);
      await page.click('.round .main');
    }
    await until(/three out of three/);
  });

  await check('the viva asks two partners about their own numbers', async () => {
    await go('rc-lowpass/measure');
    await read(0, '2'); await until(/looks like the input/);
    await read(1, '0.6'); await page.waitForSelector('.rows li:nth-child(2)[data-state=right]');
    await read(0, '1.69'); await until(/that is the output/);
    await page.click('[data-mode=report]');
    await page.click('[data-do=viva]');
    await page.fill('[name=a]', 'Ada'); await page.fill('[name=b]', 'Bob');
    await page.click('.names .main');
    await until(/your output is 1\.69/);
    const answer = async (t) => { await page.fill('.floor textarea', t); await page.click('.floor form button'); };
    await answer('the capacitor needs time to fill up');
    await until(/what is the input doing/);
    ok(await page.locator('.seat.on h3').innerText() === 'Bob', 'the turn did not pass to the partner');
    await answer('it turns around before the capacitor is full');
    await until(/missing piece/);
    await snap('viva');
    await page.locator('.after .main').click();
    await until(/your first number was 2/);
    await answer('we moved the probe, and the number was the same as the input');
    await page.locator('.after .main').click({ timeout: 15000 });
    await until(/raise the frequency to 5 kilohertz/);
    await answer('it gets bigger I guess');
    await until(/do you agree/);
    await answer('no, smaller, there is less time to charge');
    await until(/simulator says 0\.61/, 20000);
    await page.waitForFunction(() => /0\.61/.test(document.querySelector('.head').innerText));
    await page.locator('.after .main').click();
    await page.locator('.chips button', { hasText: 'Finish here' }).click();
    const card = await page.locator('.vivacard').innerText();
    ok(/Ada[\s\S]*time to fill up[\s\S]*Bob[\s\S]*turns around/.test(card), card);
    await snap('viva-card');
    await page.click('[data-close]');
  });

  await check('a voice goes through every circuit', async () => {
    for (const key of KEYS.filter((k) => k !== 'bridge-reservoir')) {
      await go(`${key}/try`);
      await page.click('[data-source=voice]');
      await page.waitForFunction(() => /Real speed/.test(document.querySelector('.pace').innerText));
      await page.waitForTimeout(5500);
      ok(/after/.test(await head()), await head());
      await page.click('[data-wet="0"]');
      await snap(`${key}-voice`);
    }
  });

  await check('a right number that proves nothing, then a circuit that tells the two apart', async () => {
    await go('bjt-bias/measure');
    await read(0, '3.85');
    await until(/across the transistor/);
    await read(0, '4.93');
    await until(/proves nothing yet/);
    await snap('undecided');
    await page.locator('.chips button', { hasText: 'Change RC' }).click();
    await until(/easy to tell apart/);
    ok(!/4\.93/.test(await head()), await head());
  });

  await check('a photo of a scope becomes a reading', async () => {
    await go('rc-lowpass/measure');
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.click('[data-do=photo]')]);
    await chooser.setFiles(path.join(ROOT, 'examples/scope.png'));
    await page.waitForSelector('.photo', { timeout: 20000 });
    await page.selectOption('[name=volts]', '0.5');
    await page.selectOption('[name=seconds]', '0.0005');
    await page.click('.photo form .main');
    await page.waitForSelector('[data-use]', { timeout: 20000 });
    await snap('photo');
    await page.click('[data-use]');
    await until(/filled in 2 rows/);
    await page.locator('.rows li').nth(0).locator('button').click();
    await until(/that is the output/);
  });

  await check('the spoken exam listens for ideas and remembers what was missing', async () => {
    await page.click('[data-mode=report]');
    await page.click('[data-do=oral]');
    await until(/why does the output get smaller/);
    await page.fill('.oral textarea', 'The capacitor voltage is the output');
    await page.click('.oral .main');
    await page.waitForSelector('.ideas .yes');
    await page.locator('.chips button', { hasText: 'Next question' }).click();
    await until(/prove your probe/);
    await page.locator('.chips button', { hasText: 'Leave the exam' }).click();
    await page.click('[data-do=card]');
    await until(/really proves the output.*still missing/);
    ok(/Proves the output/.test(await page.locator('dialog').innerText()), 'readings missing from the lab card');
    await snap('card');
    await page.click('[data-close]');
    await go('diode-halfwave/study');
    await go('rc-lowpass/study');
    await until(/last time one idea was missing/);
  });

  if (await page.evaluate(async () => { const a = JSON.parse(sessionStorage.account); return (await (await fetch('/api/tutor/', { headers: { Authorization: `Bearer ${a.token}` } })).json()).game; })) {
    await check('student against the network, five rounds', async () => {
      await go('rc-lowpass/play');
      await page.click('[data-net]');
      for (let k = 0; k < 5; k++) {
        await page.locator('.choices button').first().click();
        await page.locator('.next button').waitFor();
        if (k < 4) await page.locator('.next button').click();
      }
      const net = Number(await page.locator('.tally b').nth(1).innerText());
      ok(net >= 3, `the network only got ${net}`);
      await snap('game');
      await page.keyboard.press('Escape');
    });
  } else console.log('skip  the network game (PyTorch is not installed)');

  await check('every part answers a click, the math agrees with ngspice', async () => {
    for (const key of KEYS) {
      await go(`${key}/try`);
      for (const id of await page.locator('[data-part][role]').evaluateAll((a) => a.map((n) => n.dataset.part))) {
        await page.locator(`[data-part="${id}"] .hit`).click();
        await page.waitForSelector('.partcard h3');
        await page.keyboard.press('Escape');
        ok(await page.locator('.partcard').count() === 0, `${id} card stays open`);
      }
      await page.locator('.tray button', { hasText: 'Show the math' }).click();
      await page.waitForSelector('.math.open');
      await page.waitForTimeout(350);
      await snap(`${key}-math`);
      for (const t of await page.locator('.versus').allInnerTexts()) {
        const [a, b] = t.match(/[−-]?\d+(\.\d+)?/g).map((x) => Math.abs(parseFloat(x.replace('−', '-'))));
        ok(Math.abs(a - b) <= 0.09 * Math.max(a, b), `${key}: ${t}`);
      }
      await page.click('[aria-label="Close the math"]');
    }
  });

  await check('nothing scrolls or spills at 1280, 1366, 1536 and 1920', async () => {
    for (const [width, height] of [[1280, 720], [1366, 768], [1536, 864], [1920, 1080]]) {
      await page.setViewportSize({ width, height });
      for (const h of ['', 'rc-lowpass/study', 'bjt-bias/try', 'bridge-reservoir/play', 'opamp-integrator/scope', 'diode-halfwave/measure', 'a7/2/try', 'a2/4/measure', 'a4/2/scope', 'a9/1/prelab']) {
        if (h) await go(h); else { await page.goto(`${url}#/`); await page.waitForSelector('.shelf'); }
        const r = await page.evaluate(() => ({ x: document.documentElement.scrollWidth - innerWidth, y: document.documentElement.scrollHeight - innerHeight, stage: document.querySelector('.stage')?.clientHeight ?? 999 }));
        ok(r.x <= 0 && r.y <= 0 && r.stage >= 300, `${width} ${h} ${JSON.stringify(r)}`);
        await snap(`${width}-${h.replaceAll('/', '-') || 'home'}`);
      }
    }
    await page.setViewportSize({ width: 390, height: 844 });
    for (const h of ['rc-lowpass/study', 'bjt-bias/try', 'opamp-integrator/play', 'rc-lowpass/scope', 'diode-halfwave/measure', 'a2/4/prelab', 'a7/2/try', 'a2/4/study']) { await go(h); ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth && document.querySelector('.stage').clientWidth <= innerWidth && [...document.querySelectorAll('.modes a')].every((a) => a.scrollWidth <= a.clientWidth + 1)), `390 ${h}`); await snap(`390-${h.replaceAll('/', '-')}`); }
    await page.setViewportSize({ width: 1366, height: 768 });
  });

  await check('an exam: attempts run out, nothing is given away, and handing in is final', async () => {
    await page.goto(`${url}#/`);
    await page.click('.shelf.exam .runs a >> nth=0');
    await page.waitForSelector('.questions');
    await page.click('[data-mode=measure]');
    await page.waitForSelector('#read0');
    ok(await page.locator('.modes a').count() === 3, 'an exam offers more than questions, readings and handing in');
    for (const v of ['1', '2', '2.8']) { await read(0, v); await page.waitForFunction((n) => new RegExp(`Attempt ${n} of 3`).test(document.querySelector('.rows .result').textContent), ['1', '2', '2.8'].indexOf(v) + 1); }
    ok(!/right|expected|wrong/i.test(await page.locator('.desk').innerText()), 'the exam talks about the result');
    await snap('exam');
    await ask('what should the output be?');
    await page.waitForFunction(() => /one hint/.test(document.querySelector('.did').innerText));
    ok(!/2\.79|2\.8/.test(await said()), await said());
    await page.click('[data-mode=report]');
    await page.click('[data-do=submit]');
    await page.click('[data-yes]');
    await until(/handed in/);
    await page.click('[data-mode=measure]');
    await page.waitForSelector('#read0:disabled');
  });

  await check('the instructor releases the exam and gives another lab as one', async () => {
    await signOut(); await signIn('instructor');
    await page.waitForSelector('.teach li');
    const lab = (t) => page.locator('.teach li', { hasText: t });
    await lab('Mock exam').locator('button', { hasText: 'See the class' }).click();
    ok(/student\s+1 of 12\s+1/.test(await page.locator('dialog').innerText()), await page.locator('dialog').innerText());
    await page.click('[data-close]');
    await snap('teach');
    await lab('Mock exam').locator('button', { hasText: 'Release the results' }).click();
    await lab('Mock exam').locator('button', { hasText: 'Hide the results' }).waitFor();
    await lab('Experiment 3').locator('button', { hasText: 'Give as exam' }).click();
    await page.click('dialog .main');
    await page.locator('[data-list=exam] li', { hasText: 'Experiment 3' }).waitFor();
    await signOut(); await signIn('student');
    await page.waitForSelector('.shelf');
    ok(await page.locator('.shelf.exam').count() === 1 && /Experiment 3/.test(await page.locator('.shelf.exam').innerText()), 'Experiment 3 is not an exam for the student');
    await page.locator('.shelf', { hasText: 'Mock exam' }).locator('.runs a').first().click();
    await page.click('[data-mode=measure]');
    await page.waitForSelector('.rows li[data-state=right]');
    ok(/Expected 2\.79/.test(await page.locator('.desk').innerText()), 'the results are not shown');
  });

  await check('the instructor builds an exam: one sentence, new values, and students get it', async () => {
    await signOut(); await signIn('instructor');
    await page.click('[data-build]');
    await page.fill('#wish', 'two circuits, a zener regulator and a mosfet'); await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelectorAll('.paper-exam li:not([aria-busy])').length === 2);
    await page.locator('.pick label', { hasText: 'Comparator' }).click();
    await page.waitForFunction(() => document.querySelectorAll('.paper-exam li:not([aria-busy])').length === 3);
    const box = page.locator('.paper-exam li').last();
    await box.locator('[data-part=ri3]').fill('2.2k'); await page.keyboard.press('Tab');
    await page.waitForFunction(() => /2\.2 kΩ/.test(document.querySelector('.paper-exam li:last-child [data-part=ri3]').value));
    await box.locator('[data-part=ri3]').fill('lots'); await page.keyboard.press('Tab');
    ok(await box.locator('[data-part=ri3]').inputValue() === '2.2 kΩ', 'a wrong value stays in the box');
    ok(await page.locator('.picture svg .part').count() > 10, 'the drawings are missing');
    await page.fill('.paper-exam .title', 'Spring exam');
    await snap('exam-builder');
    await page.click('[data-give]');
    await page.locator('[data-list=exam] li', { hasText: 'Spring exam' }).waitFor();
    await signOut(); await signIn('student');
    await page.locator('.shelf.exam', { hasText: 'Spring exam' }).locator('.runs a').last().click();
    await page.waitForSelector('#read0');
    ok(/Generator: triangle/.test(await page.locator('.desk').innerText()), 'the generator settings are missing');
    ok(/2\.2 kΩ/.test(await page.locator('.parts').textContent()), 'the drawing shows the old value');
    await go('a8/1/study'); // practice on the same circuit is still open
  });

  await check('signing out closes everything', async () => {
    await go('rc-lowpass/try');
    await signOut();
    ok(!(await page.evaluate(() => sessionStorage.account)), 'the account is still stored');
  });

  await check('no script errors, and nothing left this computer', async () => {
    ok(!trouble.length, trouble.slice(0, 3).join(' | '));
    ok(!outside.length, outside.slice(0, 3).join(' | '));
  });

  await browser.close();
  server.kill();
  fs.rmSync(home, { recursive: true, force: true, maxRetries: 5 });
  console.log(failed ? `\n${failed} failed` : '\nAll passed');
  process.exit(failed ? 1 : 0);
})();

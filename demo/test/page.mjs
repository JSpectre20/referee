// SPDX-License-Identifier: Apache-2.0
// The finished page in a real browser, used the way a visitor would.
//   CHROME=/path/to/chrome PLAYWRIGHT=/path/to/playwright-core/index.mjs node demo/test/page.mjs [screenshot folder]
// The parts below do not depend on each other: four run at a time. ONLY=name,name runs some of them.
const { chromium } = await import(process.env.PLAYWRIGHT || 'playwright-core');
import fs from 'fs';
import { AsyncLocalStorage } from 'async_hooks';
const page = new URL('../dist/referee-demo.html', import.meta.url).href, shots = process.argv[2];
let bad = 0, count = 0;
const parts = [], here = new AsyncLocalStorage();
const part = (name, run) => parts.push({ name, run });
const check = (ok, what) => { count++; here.getStore().push(`${ok ? 'ok    ' : 'FAILED'} ${what}`); if (!ok) bad++; };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
async function open(width, height, extra = {}, hash = '') {
  const c = await browser.newContext({ viewport: { width, height }, offline: true, ...extra }), p = await c.newPage();
  p.errors = [];
  p.on('pageerror', e => p.errors.push(e.message)); p.on('console', m => m.type() === 'error' && p.errors.push(m.text()));
  p.on('request', r => /^https?:/.test(r.url()) && p.errors.push('asked the network for ' + r.url()));
  await p.addInitScript(() => { window.WRITTEN = new Set(); const f = CanvasRenderingContext2D.prototype.fillText; CanvasRenderingContext2D.prototype.fillText = function (s, ...a) { WRITTEN.add(String(s).replace(/\s/g, ' ')); return f.call(this, s, ...a); }; });
  await p.goto(page + hash);
  await p.waitForFunction(() => document.documentElement.dataset.ready, null, { timeout: 20000 });
  p.shot = async n => shots && p.screenshot({ path: `${shots}/${n}.png` });
  return p;
}
const text = (p, q) => p.locator(q).innerText(), color = (p, q) => p.evaluate(q => getComputedStyle(document.querySelector(q)).backgroundColor, q);
const word = p => p.evaluate(() => document.getElementById('word').innerText.replace(/\s+/g, ' ').toUpperCase());
async function drag(p, q, dx) {
  const b = await p.locator(q).boundingBox(), x = b.x + b.width / 2, y = b.y + b.height / 2;
  await p.mouse.move(x, y); await p.mouse.down();
  for (let k = 1; k <= 12; k++) await p.mouse.move(x + dx * k / 12, y);
  await p.mouse.up(); await p.waitForTimeout(450);
}

part('call', async () => {
  const p = await open(1440, 900, { reducedMotion: 'reduce' });
  check(await word(p) === 'CAN’T TELL' && /wrong/.test(await text(p, '#other')), 'opens on 247 ns: the chip can’t tell, the other checker is wrong');
  await drag(p, '#wire .grab[aria-label^=End] .ring', 300); await p.shot('pass');
  check(await word(p) === 'PASS' && /Certain: at least 250/.test(await text(p, '#says')) && /in spec/.test(await text(p, '#truth')) && /over the 250/.test(await text(p, '#truthsub')) && await color(p, '#word') === 'rgb(22, 195, 160)', 'pulled long: PASS, in its words and its color');
  await p.waitForFunction(() => location.hash.startsWith('#pulse='), null, { timeout: 3000 }).catch(() => {}); check(p.url().includes('#pulse='), 'the address holds the state');
  const url = p.url();
  await drag(p, '#wire .grab[aria-label^=End] .ring', -440); await p.shot('violation');
  check(await word(p) === 'VIOLATION' && /Certain: under 250/.test(await text(p, '#says')) && /too short/.test(await text(p, '#truth')) && /under the 250/.test(await text(p, '#truthsub')) && await color(p, '#word') === 'rgb(255, 80, 56)', 'pulled short: VIOLATION, in its words and its color');
  await drag(p, '#wire .grab[aria-label^=Minimum] .ring', -170);
  const lim = await p.evaluate(() => call.limit); check(await word(p) !== 'VIOLATION' && lim < 250, 'an easier rule changes the answer: ' + await word(p) + ' at ' + lim + ' ns');
  check(/pulses tried/.test(await text(p, '#dare')) && /Referee 0/.test(await text(p, '#dare')), await text(p, '#dare'));
  await p.locator('#wire .grab[aria-label^=End]').focus();
  for (let k = 0; k < 12; k++) await p.keyboard.press('PageUp');
  await p.waitForTimeout(300); check(await word(p) === 'PASS', 'the keyboard does the same');
  // the chip's answer at every nanosecond against the truth
  const r = await p.evaluate(async () => { let wrong = 0, n = 0; for (let w = 105; w < 560; w += .5) { const q = await chip.ask('pulse', { limit: call.data.first, rise: .25, fall: .25 + w / NS }); n++; if (q.verdict === 1 && w < 250 || q.verdict === 2 && w >= 250) wrong++; } return [n, wrong]; });
  check(r[1] === 0, `${r[0]} lengths through the page: ${r[1]} wrong`);
  // what the page shows for a pulse and a rule is what the chip says about that pulse and the rule of that many nanoseconds
  const told = await p.evaluate(async () => { const bad = []; let n = 0; const was = [call.w, call.limit];
    for (const ns of [170, 250, 340, 500]) for (let w = Math.max(105, ns - 70); w <= Math.min(570, ns + 90); w += 5) {
      const answer = async () => { while (call.v === null) await new Promise(q => setTimeout(q, 2)); };
      if (n % 2) { call.setLimit(ns); call.v = null; call.set(w); } else { call.setLimit(ns === 500 ? 300 : ns + 5); call.v = null; call.set(w); await answer(); call.v = null; call.setLimit(ns); }  // (by the pulse, or by the rule)
      await answer();
      const q = await chip.ask('pulse', { limit: call.data.limits.findIndex(l => l.ns === ns), rise: .25, fall: .25 + w / NS }); n++;
      if (call.v !== q.verdict || !document.querySelector('#wire').textContent.includes(`min ${ns} ns`)) bad.push([ns, w]); }
    call.setLimit(was[1]); call.set(was[0]); await new Promise(q => setTimeout(q, 500)); return { n, bad }; });
  check(!told.bad.length, `${told.n} pulses at four rules: the word is the chip's word for the rule that stands there ${told.bad.slice(0, 5).join(' ')}`);
  // the strip under the pulse: at every length the color that is drawn there is the answer the chip gives there
  const strip = await p.evaluate(async () => { const box = [...document.querySelectorAll('#wire rect')].filter(q => q.getAttribute('height') === '30'), bad = [], seen = new Set(); let n = 0;
    for (let w = 40; w < 560; w += 4) { const q = await chip.ask('pulse', { limit: call.i, rise: .25, fall: .25 + w / NS }), x = call.x(w), at = box.find(b => x >= +b.getAttribute('x') && x < +b.getAttribute('x') + +b.getAttribute('width'));
      n++; seen.add(q.verdict); const near = box.some(b => Math.abs(x - +b.getAttribute('x')) < 3 * call.k); if (!near && (!at || at.getAttribute('fill') !== ['#ffcb05', '#16c3a0', '#ff5038'][q.verdict])) bad.push(w); }
    return { n, bad, kinds: seen.size }; });
  check(!strip.bad.length && strip.kinds === 3, `the strip shows the chip's answer at ${strip.n} lengths ${strip.bad}`);
  check(!p.errors.length, 'no errors ' + p.errors);
  const q = await open(1440, 900, { reducedMotion: 'reduce' }, url.slice(url.indexOf('#')));
  check(await word(q) === 'PASS', 'a shared address opens the same pulse');
});
part('why', async () => {
  const p = await open(1440, 900, { reducedMotion: 'reduce' });
  await p.locator('#twins').scrollIntoViewIfNeeded(); await p.waitForTimeout(300);
  check(/third verdict/.test(await text(p, '#twinsay')), 'the twins agree');
  const names = await p.evaluate(() => [...document.querySelectorAll('#twins text')].map(t => t.textContent).join('|')); check(names.includes('Pulse A: 241.7 ns, too short|15 high samples|Can’t tell') && names.includes('Pulse B: 258.3 ns, in spec|15 high samples|Can’t tell'), 'and each says what is true of it');
  await drag(p, '#twins .grab[aria-label="End of pulse B"] .ring', 60);
  check(/against 16/.test(await text(p, '#twinsay')) && /inside the guard band/.test(await text(p, '#twinsay')), 'one look more: ' + await text(p, '#twinsay'));
  await drag(p, '#twins .grab[aria-label="End of pulse A"] .ring', -300);
  check(/certain/.test(await text(p, '#twinsay')), 'far enough: ' + await text(p, '#twinsay'));
  await p.locator('#lots').scrollIntoViewIfNeeded(); await p.waitForTimeout(1200);
  await p.click('#lots'); await p.waitForFunction(() => race.n >= 11000 && !race.busy, null, { timeout: 20000 });
  const [w0, w1, n] = await p.evaluate(() => [...race.wrong, race.n]);
  check(w0 === 0 && w1 > 150 && w1 < 1500, `${n} random pulses: chip ${w0} wrong, yes-or-no checker ${w1} wrong`); await p.shot('race');
  check(!p.errors.length, 'no errors ' + p.errors);
});
part('stage', async () => {
  const p = await open(1440, 900, { reducedMotion: 'reduce' });
  const settle = async id => { await p.waitForFunction(i => stage.r && stage.r.id === i && !stage.fresh && !stage.waiting, id, { timeout: 20000 }); };
  await p.locator('.stage').scrollIntoViewIfNeeded(); await settle('uart');
  check(/^\s*25 pass\./.test(await text(p, '#line')) && await p.evaluate(() => ['≥ 8.507 µs', '≤ 8.854 µs', 'every level', 'a single low bit'].every(q => WRITTEN.has(q)) && !WRITTEN.has('≤ 8.507 µs')), 'the summary and the limits, as in the contract: ' + (await text(p, '#line')).slice(0, 60).replace(/\s+/g, ' '));
  await p.fill('#says-in', 'Referee'); await p.waitForTimeout(700);
  check((await p.evaluate(() => stage.text.map(t => String.fromCharCode(t[4])).join(''))) === 'Referee', 'typed text comes out of the wire');
  // cut the second stop bit short with the mouse
  const at = await p.evaluate(() => { const s = stage, e = s.edges.TX, k = 4, b = document.getElementById('scope').getBoundingClientRect(), [t, u] = s.lane(0); return { x: b.left + s.x(e[k]), y: b.top + (t + u) / 2, before: s.r.judged.filter(j => j.verdict === 2).length }; });
  await p.mouse.move(at.x, at.y); await p.waitForTimeout(60); await p.shot('hover'); await p.mouse.down();
  for (let k = 1; k < 5; k++) { await p.mouse.move(at.x + 2 * k, at.y); await p.waitForTimeout(30); }
  await p.mouse.up(); await p.waitForTimeout(500); await p.shot('pulled');
  const viol = await p.evaluate(() => stage.r.judged.filter(j => j.verdict === 2).length);
  check(at.before === 0 && viol > 0, `an edge pulled by hand: ${viol} violation(s)`);
  check(/“Referee”, as sent/.test(await text(p, '#rdec')) && /Violation\s+.* too short/.test(await text(p, '#rref')) && await p.evaluate(() => document.getElementById('ruling').dataset.verdict === '2'), `the ruling: ${(await text(p, '#rdec')).replace('\n', ': ')} | ${(await text(p, '#rref')).replace('\n', ': ')}`);
  const shared = p.url().slice(p.url().indexOf('#'));
  { const q = await open(1440, 900, { reducedMotion: 'reduce' }, shared); await q.waitForFunction(() => stage.r && !stage.fresh && !document.getElementById('ruling').hidden, null, { timeout: 15000 });
    check(await q.evaluate(() => stage.r.judged.some(j => j.verdict === 2) && stage.word() === 'Referee'), 'the address brings back the text and the pulled edge: ' + shared); await q.context().close(); }
  { const [d] = await Promise.all([p.waitForEvent('download'), p.click('#vcd')]), v = fs.readFileSync(await d.path(), 'utf8');
    const say = c => (v.match(new RegExp(`^b${c} `, 'gm')) || []).length, sum = await p.evaluate(() => stage.r.judged.reduce((c, j) => (c[j.verdict]++, c), [0, 0, 0]));
    check(/\$enddefinitions/.test(v) && say('01') === sum[1] && say('10') === sum[2] && say('11') === sum[0] && sum[2] > 0, `${d.suggestedFilename()}: ${sum[1]} pass, ${sum[2]} violation(s), ${sum[0]} can’t tell in it, as on the page`); }
  await p.click('#undo'); await p.waitForTimeout(400);
  check(await p.evaluate(() => document.getElementById('ruling').hidden), 'the ruling goes with it');
  check(await p.evaluate(() => !stage.r.judged.some(j => j.verdict === 2)), 'put back: no violation');
  await p.click('#break'); await p.waitForFunction(() => stage.patches.length && !stage.drag); await p.waitForTimeout(500); await p.shot('broken');
  check(await p.evaluate(() => stage.r.judged.some(j => j.verdict === 2)), 'one click breaks an edge: ' + (await text(p, '#rref')).replace('\n', ': ') + ', decoder: ' + (await text(p, '#rdec')).split('\n')[1]);
  await p.click('#p-spi'); await settle('spi');
  for (const b of ['#next', '#next', '#next', '#late', '#late', '#late', '#in', '#out', '#fit']) { await p.click(b); await p.waitForTimeout(80); }
  await p.waitForTimeout(400); check(await p.evaluate(() => stage.patches.length === 1), 'the buttons pull an edge too'); await p.shot('buttons');
  check(!p.errors.length, 'no errors ' + p.errors);
});
part('motion', async () => {  // as most people have it: switch, press and scroll while things are playing
  const p = await open(1440, 900);
  await p.waitForTimeout(700); await p.shot('entering');
  await p.locator('#race').scrollIntoViewIfNeeded(); await p.waitForTimeout(700); await p.locator('#more').scrollIntoViewIfNeeded();
  for (let k = 1; k < 5; k++) { await p.waitForFunction(n => race.n >= 1000 * n && !race.busy, k, { timeout: 15000 }); await p.click('#more'); }
  await p.waitForFunction(() => race.n >= 5000 && !race.busy, null, { timeout: 15000 }); check(await p.evaluate(() => race.wrong[0] === 0), 'five times a thousand calls, animated');
  await p.locator('.stage').scrollIntoViewIfNeeded(); await p.waitForTimeout(500);
  for (const id of ['i2c', 'spi', 'usb_ls', 'qspi', 'uart', 'can', 'vga_sync']) { await p.click('#p-' + id); await p.waitForTimeout(id === 'spi' ? 1500 : 130); }
  for (const b of ['#run', '#in', '#run', '#break', '#out', '#next', '#fit', '#late']) { await p.click(b).catch(() => {}); await p.waitForTimeout(60); }
  await p.waitForTimeout(1200); await p.click('#p-spi'); await p.waitForTimeout(3000); await p.shot('playing');
  await p.locator('#layout').scrollIntoViewIfNeeded(); await p.waitForTimeout(800); await p.click('#p-ps2'); await p.waitForTimeout(900);
  check(!p.errors.length, 'switching and pressing while it plays: no errors ' + p.errors);
});
part('tester', async () => {  // what a tester found on 27 December: each stays fixed
  const p = await open(1440, 900), v = () => p.evaluate(() => stage.r && stage.r.judged.filter(j => j.verdict === 2).length), settle = () => p.waitForFunction(() => stage.r && !stage.fresh && !stage.drag && !stage.trying, null, { timeout: 15000 });
  await p.locator('.stage').scrollIntoViewIfNeeded(); await settle(); await p.waitForTimeout(300);
  await p.dblclick('#break'); await p.waitForTimeout(1500); check(await v() > 0, 'a double click on Break breaks it once');
  await p.click('#undo'); await p.waitForTimeout(400);
  for (const then of ['#p-spi', '#undo', '#says-in']) {
    if (then !== '#p-spi') { await p.click('#p-uart'); await settle(); }
    await p.click('#break'); await p.waitForFunction(() => stage.patches.length, null, { timeout: 5000 }); await p.waitForTimeout(150);
    if (then === '#says-in') await p.fill(then, 'Hello'); else await p.click(then);
    await p.waitForTimeout(900); await settle();
    check(await p.evaluate(() => !stage.drag && !stage.patches.length && document.getElementById('ruling').hidden), `${then} in the middle of a break leaves a clean stage`);
  }
  check(!p.errors.length, 'no errors ' + p.errors);
  const at = async (hash, w = 1440, h = 900, more = {}) => { const q = await open(w, h, { reducedMotion: 'reduce', ...more }, hash); await q.waitForFunction(() => stage.r && !stage.fresh, null, { timeout: 15000 }); await q.waitForTimeout(500); return q; };
  let q = await at('#can?pull=can.16242.16479');
  check(await q.evaluate(() => document.getElementById('ruling').dataset.verdict === 'none' && /No verdict/.test(document.getElementById('rref').innerText) && !stage.r.judged.some(j => j.verdict !== 1)), 'fewer intervals to judge is not called a verdict: ' + (await text(q, '#rref')).split('\n').pop());
  q = await at('#usb_ls?pull=D%2B.7374.7450'); check(await q.evaluate(() => stage.patches.length === 1 && location.hash.includes('usb_ls')), 'a USB link keeps its pull');
  q = await at('#uart?pull=TX.5751.6171_TX.5230.6101'); check(await q.evaluate(() => stage.edges.TX.includes(6171) && stage.edges.TX.includes(6101) && location.hash.endsWith('TX.5751.6171_TX.5230.6101')), 'two pulls in an address: both edges exactly where it says');
  q = await at('#ws2812?say=FFFFFF-000000'); check(await q.evaluate(() => /LED 1: red FF, green FF, blue FF/.test(stage.text.map(t => t[2]).join()) && stage.typed === 'ffffff-000000'), 'colors come with the address');
  for (const bad of ['#pulse=1.2.3,250', '#pulse=abc', '#pulse=300,99999', '#uart?say=%F0%9F%98%80&pull=TX.1.99999999_X.2.3_TX.x.y', '#i2c?say=zz', '#uart?say=' + 'a'.repeat(5000), '#%00<img src=x onerror=alert(1)>']) {
    q = await at(bad); check(!q.errors.length && await q.evaluate(() => !document.body.innerText.includes('NaN') && call.i >= 14 && call.i <= 80 && call.w >= 30 && call.w <= 575 && !document.querySelector('img')), 'a bad address does no harm: ' + bad.slice(0, 60) + ' ' + q.errors); await q.context().close();
  }
  for (const h of ['#pulse=500,250', '#pulse=300,500']) { q = await at(h, 390, 844, { hasTouch: true });
    check(await q.evaluate(() => [...document.querySelectorAll('#wire .ring')].every(r => { const b = r.getBoundingClientRect(); return b.left >= 0 && b.right <= innerWidth; })), h + ' on a phone: both handles on the screen'); }
  // a finger that scrolls does not edit; one that moves sideways does
  q = await at('#uart', 390, 844, { hasTouch: true, isMobile: true });
  await q.evaluate(() => document.getElementById('scope').scrollIntoView({ block: 'center' })); await q.waitForTimeout(150);
  const cdp = await q.context().newCDPSession(q), edge = await q.evaluate(() => { const b = document.getElementById('scope').getBoundingClientRect(), [t, u] = stage.lane(0), e = stage.edges.TX.find(x => stage.x(x) > stage.gut + 60); return [b.left + stage.x(e), b.top + (t + u) / 2]; });
  const swipe = async (dx, dy) => { const f = (type, x, y) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] }); await f('touchStart', ...edge); for (let k = 1; k <= 10; k++) { await f('touchMove', edge[0] + dx * k / 10, edge[1] + dy * k / 10); await q.waitForTimeout(16); } await f('touchEnd'); await q.waitForTimeout(500); };
  const y0 = await q.evaluate(() => scrollY); await swipe(12, -170);
  check(await q.evaluate(y => scrollY !== y && !stage.patches.length, y0), 'a finger that scrolls over the waves changes nothing');
  await q.evaluate(y => scrollTo(0, y), y0); await q.waitForTimeout(300); await swipe(24, 2);
  check(await q.evaluate(() => stage.patches.length === 1), 'a finger that moves an edge sideways pulls it'); check(!q.errors.length, 'no errors ' + q.errors);
});
part('sizes', async () => { for (const [w, h] of [[1920, 1080], [1024, 768], [820, 1180], [390, 844], [360, 640]]) {
  const p = await open(w, h, { reducedMotion: 'reduce', hasTouch: w < 900 });
  for (const id of ['why', 'speak', 'die', 'proof']) { await p.evaluate(i => document.getElementById(i).scrollIntoView(), id); await p.waitForTimeout(150); }
  const o = await p.evaluate(() => ({ over: document.documentElement.scrollWidth - innerWidth, hero: document.getElementById('call').offsetHeight - innerHeight }));
  check(o.over <= 0 && !p.errors.length, `${w} x ${h}: nothing sticks out, no errors ${p.errors}`);
  if (shots) { await p.evaluate(() => scrollTo(0, 0)); await p.waitForTimeout(200); await p.shot(`hero-${w}`); await p.screenshot({ path: `${shots}/full-${w}.png`, fullPage: true }); }
  if (w >= 1024) check(o.hero <= 2, `${w} x ${h}: the call fits the screen (${o.hero} px over)`);
  await p.context().close();
} });
for (const third of [0, 1, 2]) part(`protocols ${third + 1}`, async () => {  // every protocol: plays as in the tests, and breaks on request
  const p = await open(1440, 900, { reducedMotion: 'reduce' });
  const settle = async id => { await p.waitForFunction(i => stage.r && stage.r.id === i && !stage.fresh && !stage.waiting, id, { timeout: 20000 }); };
  await settle('uart');
  const ids = (await p.evaluate(() => stage.list.map(s => s.id))).filter((_, k) => k % 3 === third);
  for (const id of ids) {
    await p.click('#p-' + id); await settle(id);
    const r = await p.evaluate(() => ({ v: stage.r.judged.reduce((a, j) => (a[j.verdict]++, a), [0, 0, 0]), stuck: stage.r.stuck, lost: stage.r.lost, line: document.getElementById('line').innerText, code: stage.lit.every(n => n > 0), same: JSON.stringify(stage.r.counts) === JSON.stringify(stage.s.expect.counts) || !!stage.custom }));
    check(r.v[1] && !r.v[2] && !r.stuck && !r.lost && r.code && r.same, `${id}: ${r.v[1]} pass, ${r.v[0]} can’t tell`);
    await p.click('#break');
    await p.waitForFunction(() => stage.r.judged.some(j => j.verdict === 2) || /never report a violation/.test(document.getElementById('line').innerText), null, { timeout: 15000 });
    const b = await p.evaluate(() => stage.r.judged.filter(j => j.verdict === 2).length);
    check(id === 'qspi' ? !b : b, `${id}: broken on request, ${b} violation(s)`);
    if (b) check(await p.evaluate(() => {  // the headline, the sentence and the color tell the same story
      const j = stage.ruled, q = stage.rules[j.row], off = Math.abs((j.y - j.x) * NS - q.ns), line = document.getElementById('line').innerText, head = document.getElementById('rref').innerText;
      return head.includes(stage.span(+off.toPrecision(2))) && line.includes(stage.limit(q)) && line.includes(stage.time(j.y - j.x)) && document.getElementById('ruling').dataset.verdict === '2';
    }), `${id}: ${(await text(p, '#rref')).split('\n').pop()}`);
    await p.click(b ? '#undo' : '#fit'); await p.waitForFunction(() => !stage.waiting);
    if (['i2c', 'ws2812', 'qspi', 'dynamixel', 'can'].includes(id)) await p.shot('p-' + id);
  }
  check(!p.errors.length, 'no errors ' + p.errors);
});
part('ruling', async () => {  // green is only for an edge that every rule passes; each of these was once called "inside the rules"
  const q = async h => { const p = await open(1440, 900, { reducedMotion: 'reduce' }, h); await p.waitForFunction(() => stage.r && !stage.fresh && !stage.waiting, null, { timeout: 15000 });
    const o = await p.evaluate(() => ({ v: document.getElementById('ruling').dataset.verdict, shown: document.getElementById('rbadge').innerText, tint: getComputedStyle(document.getElementById('speak')).backgroundColor, ref: document.getElementById('rref').innerText, dec: document.getElementById('rdec').innerText, line: document.getElementById('line').innerText, n: stage.patches.length, viol: stage.r.judged.filter(j => j.verdict === 2).length, lost: stage.r.lost })); await p.context().close(); return o; };
  for (const [h, v, dec, line, lost] of [
    ['#spi?pull=CS.2304.2357', '0', /Same bytes/, /before the Referee started/], ['#spi?pull=CS.2304.2913', '0', /Different bytes/, /./],
    ['#i2c?pull=SDA.3819.3896', 'none', /Same bytes/, /within 200 ns/], ['#i2c?pull=SDA.19503.19194', 'none', /./, /./], ['#smbus?pull=scl.28243.28249', 'none', /./, /within 200 ns/], ['#smbus?pull=scl.4723.4729', 'none', /./, /./],
    ['#uart?pull=TX.1583.1683', '1', /as sent/, /minimum 8.507/], ['#uart?pull=TX.3667.3042', '1', /“Li!”, not as sent/, /minimum 8.507/], ['#can?pull=can.10002.10062', '1', /^/, /recording/],
    ['#smbus?pull=sda.28851.28250', '0', /./, /./, 'lost'], ['#smbus?pull=scl.27340.27498', '1', /Same bytes/, /./], ['#uart?pull=TX.5751.5409', '2', /not as sent/, /minimum 8.507/],
  ]) {
    const o = await q(h);
    check(o.n === 1 && o.v === v && dec.test(o.dec) && line.test(o.line) && o.shown === { 0: 'Can’t tell', 1: 'Pass', 2: 'Violation', none: 'No verdict' }[v] && o.tint === 'rgb(246, 247, 249)' && (v === '2') === o.viol > 0 && !!lost === o.lost > 0 && !/inside the rules|nothing wrong/i.test(o.ref + o.dec), `${h}: ${(o.ref + ' | ' + o.dec).replace(/\n/g, ': ')}`);
  }
});
part('drags', async () => {  // an edge ends where the hand lets go, however fast it was
  for (const id of ['uart', 'ps2']) {
    const p = await open(1440, 900, { reducedMotion: 'reduce' }, '#' + id), settle = () => p.waitForFunction(() => stage.r && !stage.fresh && !stage.waiting && !stage.drag, null, { timeout: 15000 });
    await settle(); await p.locator('#scope').scrollIntoViewIfNeeded();
    let right = 0, n = 0;
    for (const [steps, gap] of [[25, 8], [8, 16], [40, 1]]) for (let k = 0; k < 4; k++) {
      await p.evaluate(() => { stage.stop(); stage.clear(); stage.again(true); }); await settle();
      const g = await p.evaluate(k => { const b = document.getElementById('scope').getBoundingClientRect(), n = stage.nets[0], [t, u] = stage.lane(0), e = stage.edges[n.name].find(e => e > stage.a + (stage.z - stage.a) * (.15 + .17 * k)); return { x: b.left + stage.x(e), y: b.top + (t + u) / 2, left: b.left, e }; }, k);
      const dx = (k % 2 ? 1 : -1) * (10 + 4 * k);
      const [lo, hi] = await p.evaluate(e => { const es = stage.edges[stage.nets[0].name], k = es.indexOf(e); return [es[k - 1] + 3, es[k + 1] - 3]; }, g.e);
      await p.mouse.move(g.x, g.y); await p.mouse.down();
      for (let i = 1; i <= steps; i++) { await p.mouse.move(g.x + dx * i / steps, g.y); await p.waitForTimeout(gap); }
      await p.mouse.up(); await settle(); n++;
      right += await p.evaluate(([x, lo, hi]) => { const q = stage.patches[0], want = clamp(Math.round(stage.t(x)), lo, hi); return q && q.to === want && stage.edges[q.net].includes(want) && location.hash.endsWith('.' + want) ? 1 : 0; }, [g.x + dx - g.left, lo, hi]);
    }
    check(right === n, `${id}: ${right} of ${n} fast drags end exactly under the hand, on the wire and in the address`); await p.context().close();
  }
  // a second pull, of an edge that is where it is only because the chip reacted to the first
  const p = await open(1440, 900, { reducedMotion: 'reduce' }, '#i2c?pull=SCL.11281.11340'); await p.waitForFunction(() => stage.r && !stage.fresh && !stage.waiting);
  const t = await p.evaluate(() => { const t = stage.edges.SCL.find(e => e > 15000); if (stage.base.edges.SCL.includes(t)) return 0; stage.take({ net: stage.nets.find(n => n.name === 'SCL'), t }); stage.pull(t + 40); return t; });
  await p.waitForFunction(() => !stage.waiting); const two = p.url().slice(p.url().indexOf('#'));
  check(t && await p.evaluate(t => stage.edges.SCL.includes(t + 40) && !stage.edges.SCL.includes(t), t), 'a second pull moves its edge too');
  const q = await open(1440, 900, { reducedMotion: 'reduce' }, two); await q.waitForFunction(() => stage.r && !stage.fresh && !stage.waiting);
  check(JSON.stringify(await q.evaluate(() => [stage.edges, stage.r.counts])) === JSON.stringify(await p.evaluate(() => [stage.edges, stage.r.counts])), 'and the address brings both back, edge for edge: ' + two);
  check(!p.errors.length && !q.errors.length, 'no errors ' + p.errors + q.errors);
});
part('links', async () => {  // the same address is the same experiment on every screen, and after turning the phone
  for (const [h, want] of [['#pulse=387,500', [387, 500, 2]], ['#pulse=575,500', [575, 500, 1]], ['#pulse=300,500', [300, 500, 2]], ['#pulse=30,170', [30, 170, 0]]]) {
    const got = [], inside = [];
    for (const [w, ht] of [[1440, 900], [390, 844], [320, 568]]) {
      const p = await open(w, ht, { reducedMotion: 'reduce' }, h);
      for (const size of [null, { width: ht, height: w }, { width: 360, height: 640 }]) {
        if (size) { await p.setViewportSize(size); await p.waitForTimeout(120); }
        got.push(JSON.stringify(await p.evaluate(() => [call.w, call.limit, call.v])));
        inside.push(await p.evaluate(() => [...document.querySelectorAll('#wire .ring')].every(r => { const b = r.getBoundingClientRect(); return b.left >= 0 && b.right <= innerWidth; })));
      }
      await p.context().close();
    }
    check(got.every(g => g === JSON.stringify(want)) && inside.every(Boolean), `${h}: ${[...new Set(got)].join(' and ')} on ${got.length} screens, handles in reach`);
  }
  const p = await open(1440, 900, { reducedMotion: 'reduce' });
  await p.locator('#wire .grab[aria-label^=End]').focus(); await p.keyboard.press('End'); await p.locator('#wire .grab[aria-label^=Minimum]').focus(); await p.keyboard.press('End');
  await p.waitForFunction(() => location.hash === '#pulse=575,500'); const before = await word(p); await p.reload(); await p.waitForFunction(() => document.documentElement.dataset.ready); await p.waitForTimeout(200);
  check(before === await word(p) && before === 'PASS', 'both handles at their ends: the same after a reload: ' + before);
  await p.click('nav a[href="#proof"]'); await p.locator('#more').scrollIntoViewIfNeeded(); await p.waitForFunction(() => race.n >= 1000 && !race.busy); await p.goBack(); await p.waitForTimeout(500);
  check(await p.evaluate(() => race.n === 1000 && call.w === 575), 'Back keeps what was counted'); check(!p.errors.length, 'no errors ' + p.errors);
});
part('input', async () => {
  const p = await open(1440, 900, { reducedMotion: 'reduce' }, '#spi'), settle = async () => { await p.waitForTimeout(60); await p.waitForFunction(() => stage.r && !stage.fresh && !stage.waiting && !stage.trying && !stage.drag, null, { timeout: 15000 }); }, bytes = () => p.evaluate(() => stage.text.filter(t => /^[0-9A-F]{2}$/.test(t[2])).map(t => t[2]).join(' '));
  await settle();
  for (const [v, wire, say] of [['0102030405060708', '01 02 03 04 05 06 07 08', ''], ['01 02 03 04 05 06 07 08 09', '01 02 03 04 05 06 07 08', 'At most 8 bytes'], ['ZZ', '01 02 03 04 05 06 07 08', 'Hex bytes only'], ['123', '01 02 03 04 05 06 07 08', 'Use two digits'], ['06, 9F', '06 9F', '']]) {
    await p.fill('#says-in', v); await settle();
    check(await bytes() === wire && (say ? (await text(p, '#line')).startsWith(say) : await p.getAttribute('#says-in', 'aria-invalid') === 'false'), `“${v}”: ${wire} on the wire${say ? ', and it says why' : ''}`);
  }
  await p.fill('#says-in', 'ZZ'); await p.click('#break'); await p.waitForFunction(() => stage.patches.length); await settle();
  check(await p.inputValue('#says-in') === '06, 9F' && await bytes() === '06 9F', 'after a bad line the field shows again what is on the wire');
  await p.click('#p-i2c'); await settle(); await p.fill('#says-in', '0102030405'); await settle();
  check(/At most 4 bytes/.test(await text(p, '#line')), 'I²C says so too'); check(!p.errors.length, 'no errors ' + p.errors);
});
part('spoken', async () => {  // the keyboard, and what is read out
  const p = await open(1440, 900);
  check(await p.getAttribute('#word', 'aria-live') === null, 'the entrance is not read out');
  await p.locator('#more').scrollIntoViewIfNeeded(); await p.waitForFunction(() => race.n >= 1000 && !race.busy, null, { timeout: 15000 });
  await p.focus('#more'); for (const n of [2000, 3000]) { await p.keyboard.press('Enter'); await p.waitForFunction(n => race.n >= n && !race.busy, n, { timeout: 8000 }); }
  check(/3,000 pulses checked. Referee: 0 wrong/.test(await p.evaluate(() => document.getElementById('told').textContent)) && await p.evaluate(() => document.activeElement.id === 'more'), 'Enter twice on “1,000 more”: the place is kept, the result is told');
  await p.click('#p-uart'); await p.locator('#scope').scrollIntoViewIfNeeded(); await p.waitForTimeout(300); await p.evaluate(() => stage.stop());
  await p.evaluate(() => { window.L = []; new MutationObserver(() => L.push(document.getElementById('line').innerText)).observe(document.getElementById('line'), { childList: true, characterData: true, subtree: true }); });
  await p.click('#break'); await p.waitForFunction(() => stage.patches.length && !stage.drag && !stage.waiting); await p.waitForTimeout(300);
  const said = await p.evaluate(() => L); check(said.length <= 2 && !said.some(s => /No rule judges/.test(s)), `one break, ${said.length} sentence(s), none of them false`);
  await p.evaluate(() => document.getElementById('undo').click()); await p.waitForTimeout(400);
  for (const stop of ['#prev', '#run']) {
    await p.click('#break'); await p.waitForFunction(() => stage.anim && stage.patches.length); await p.waitForTimeout(200); await p.click(stop); await p.waitForFunction(() => !stage.waiting && !stage.anim); await p.waitForTimeout(100);
    check(await p.evaluate(() => !document.getElementById('ruling').hidden && location.hash.includes('pull=') && (stage.r.judged.some(j => j.verdict === 2) === (document.getElementById('ruling').dataset.verdict === '2'))), `${stop} in the middle of a break: judged where it stopped`);
    await p.click('#undo'); await p.waitForFunction(() => !stage.waiting);
  }
  await p.evaluate(() => stage.stop()); await p.focus('#scope'); for (let k = 0; k < 4; k++) await p.keyboard.press('ArrowLeft');
  check(/^At .*TX (high|low)/.test(await text(p, '#line')), 'arrow keys on the waves say what is under the cursor'); check(!p.errors.length, 'no errors ' + p.errors);
});
part('no chip', async () => {  // without a chip there are no answers, and the page says so
  const raw = async (init, js = true, wait = 1500) => { const c = await browser.newContext({ viewport: { width: 1440, height: 900 }, javaScriptEnabled: js }), p = await c.newPage(); if (init) await p.addInitScript(init); await p.goto(page); await p.waitForTimeout(wait); return p; };
  const state = p => p.evaluate(() => ({ ready: document.documentElement.dataset.ready, word: document.getElementById('word').innerText, v: document.getElementById('word').dataset.verdict, fail: document.getElementById('fail').hidden ? '' : document.getElementById('fail').innerText, says: document.getElementById('says').innerText }));
  let s = await state(await raw('window.Worker = class { constructor() { setTimeout(() => this.onerror(new Event("error")), 40); } postMessage() {} terminate() {} }', true, 3000)); check(s.ready && s.v === '0' && !s.fail, 'a worker that the browser refuses: the chip runs on the page instead');
  s = await state(await raw('window.Worker = undefined', true, 3000)); check(s.ready && s.v === '0', 'no workers at all: the same');
  s = await state(await raw('window.Worker = undefined; delete window.WebAssembly')); check(!s.ready && !s.word && s.v === undefined && /did not start/.test(s.fail) && /No verdict/.test(s.says), 'no WebAssembly: no verdict, and a reason');
  s = await state(await raw('window.Worker = class { postMessage() {} terminate() {} }', true, 10800)); check(!s.word && s.v === undefined && /still starting/.test(s.fail), 'a chip that never answers: no verdict, and it says so');
  const p = await raw(null, false, 300); check(/needs JavaScript/.test(await p.locator('noscript p').innerText()) && !(await p.locator('#word').innerText()), 'no JavaScript: no verdict, and a reason');
});
part('checker', async () => {  // the yes-or-no checker, recomputed here from the page's own tallies, at every setting
  const p = await open(1440, 900, { reducedMotion: 'reduce' }); await p.locator('#lots').scrollIntoViewIfNeeded(); await p.waitForFunction(() => race.n >= 1000 && !race.busy); await p.click('#lots'); await p.waitForFunction(() => race.n >= 11000 && !race.busy, null, { timeout: 20000 });
  const seen = [];
  for (let k = 0; k < 3; k++) await p.click('#fewer');
  for (let need = 12; need <= 19; need++) {
    const o = await p.evaluate(need => { let a = 0, b = 0; for (const q of race.b) for (const [n, [short, long]] of q.looks) { if (n >= need) a += short; if (n < need) b += long; } return { a, b, shown: document.getElementById('tallyother').innerText, needs: race.needs, zero: document.getElementById('tallychip').innerText }; }, need);
    const n = v => v.toLocaleString('en-US');
    if (o.needs !== need || !o.shown.startsWith(n(o.a + o.b)) || !o.shown.includes(`${n(o.a)} false pass`) || !o.shown.includes(`${n(o.b)} false fail`) || !o.zero.startsWith('0')) check(false, `from ${need} samples: ${JSON.stringify(o)}`);
    seen.push([o.a, o.b]); if (need < 19) await p.click('#greater');
  }
  check(seen.every(([a, b], k) => a + b > 0 && (!k || a <= seen[k - 1][0] && b >= seen[k - 1][1])), 'false passes / false fails, from 12 to 19 samples: ' + seen.map(s => s.join('/')).join('  ') + ': none is free of mistakes');
  check(!p.errors.length, 'no errors ' + p.errors);
});
part('fresh', async () => {  // the finished file was made from the files beside it
  const p = await open(1440, 900, { reducedMotion: 'reduce' }), web = f => fs.readFileSync(new URL('../web/' + f, import.meta.url), 'utf8'), built = fs.readFileSync(new URL('../dist/referee-demo.html', import.meta.url), 'utf8');
  check(['app.js', 'engine.js', 'worker.js'].every(f => built.includes(web(f))) && built.includes(web('style.css').slice(-6000)), 'dist holds the scripts and the styles of web/ as they are now');
  const git = (await import('child_process')).execFileSync('git', ['log', '-1', '--format=%h', '--', 'src'], { cwd: new URL('../..', import.meta.url).pathname }).toString().trim();
  check(git && built.includes(`(revision ${git})`), 'and the revision it names is the last change of src/: ' + git); check(!p.errors.length, 'no errors ' + p.errors);
});
part('still', async () => {  // a button that is pressed again and again stays under the hand
  for (const [w, h] of [[1536, 730], [1920, 1080], [1024, 768], [390, 844]]) {
    const p = await open(w, h, { reducedMotion: 'reduce', hasTouch: w < 500 }), at = q => p.evaluate(q => { const b = document.querySelector(q).getBoundingClientRect(); return [b.left, b.top + scrollY, b.width].map(v => Math.round(v * 2) / 2).join(); }, q);
    await p.locator('#race').scrollIntoViewIfNeeded(); await p.waitForFunction(() => race.n >= 1000 && !race.busy); await p.locator('#tune').scrollIntoViewIfNeeded();
    const seen = new Set(), below = new Set(), look = async () => { seen.add(await at('#fewer') + ' ' + await at('#greater')); below.add(await at('.key')); };
    await look(); for (let k = 0; k < 3; k++) { await p.click('#fewer'); await look(); } for (let k = 0; k < 7; k++) { await p.click('#greater'); await look(); }
    check(seen.size === 1 && below.size === 1, `${w} x ${h}: from 12 to 19 samples, − and + and the text below stay where they are (${seen.size}, ${below.size})`);
    if (w > 760) {
      await p.waitForFunction(() => stage.r && !stage.fresh && !stage.waiting); const before = [await at('#break'), await at('#run'), await at('#steps'), await at('#fit')].join(' ');
      await p.click('#break'); await p.waitForFunction(() => stage.patches.length && !stage.waiting && !stage.drag); check(before === [await at('#undo'), await at('#run'), await at('#steps'), await at('#fit')].join(' '), `${w} x ${h}: breaking an edge moves no button`);
    }
    check(!p.errors.length, 'no errors ' + p.errors); await p.context().close();
  }
});
part('opening', async () => {  // calm: nothing moves or changes color before the visitor does something; and the UART opens on a clean trace
  const p = await open(1440, 900), seen = new Set(), look = () => p.evaluate(() => [call.w, call.limit, document.getElementById('word').innerText, getComputedStyle(document.getElementById('call')).backgroundColor, document.getElementById('wire').innerHTML.length].join());
  for (let k = 0; k < 25; k++) { seen.add(await look()); await p.waitForTimeout(120); }
  check(seen.size === 1 && [...seen][0].startsWith('247,250,Can’t tell'), 'three seconds without a hand: ' + [...seen].join(' then '));
  await p.locator('.stage').scrollIntoViewIfNeeded(); await p.waitForTimeout(500);
  const u = await p.evaluate(() => ({ v: stage.r.judged.map(j => j.verdict), playing: stage.playing, all: stage.head >= stage.z, said: stage.text.map(t => String.fromCharCode(t[4])).join('') }));
  check(u.v.length === 25 && u.v.every(v => v === 1) && !u.playing && u.all && u.said === 'Hi!', `the UART opens paused on “${u.said}”, ${u.v.length} intervals, all pass`);
  const words = await p.evaluate(async () => { let s = ''; document.getElementById('code').style.display = 'none'; for (const q of stage.list) { stage.pick(q.id); while (!stage.r || stage.waiting) await new Promise(f => setTimeout(f, 10)); s += '\n' + document.body.innerText; } return s + [...WRITTEN].join('\n'); });
  const odd = words.match(/\blooks?\b|colour|metres|modelled|licence|one-bit memor|zero wrong verdicts costs|not the evidence|blame|won’t guess|this example.s|faulty device/gi); check(!odd, 'engineering words, US spelling, for every protocol ' + (odd || ''));
  check(!p.errors.length, 'no errors ' + p.errors);
});
part('plain', async () => {  // looks: forced colors, licences, the picture of the die
  const p = await open(1440, 900, { reducedMotion: 'reduce', forcedColors: 'active', colorScheme: 'dark' });
  check(await color(p, '.strip') === 'rgb(255, 255, 255)' && await color(p, '.scope') === 'rgb(255, 255, 255)', 'forced colors: the pictures keep a ground they can be seen on');
  check(await p.evaluate(() => { const t = document.querySelector('.licenses pre').textContent; return ['SIL OPEN FONT LICENSE', 'Archivo Project Authors', 'Martian Mono Project Authors', 'Wilson Snyder', 'Artistic License 2.0', 'Rich Felker', 'Emscripten authors', 'LLVM'].every(q => t.includes(q)); }), 'the licenses of everything inside are inside');
  check(!/\/home\/|\/Users\//.test(await p.evaluate(async () => new TextDecoder('latin1').decode(await unzip('x-wasm')) + document.documentElement.outerHTML)), 'no path of the computer that built it');
  check(await p.evaluate(() => /revision [0-9a-f]{7,}\)/.test(document.getElementById('proof').textContent)), 'it names the revision it runs');
  check(await p.evaluate(() => { const d = die.d, r = stage.r; let n = 0; const at = new Set(); for (let i = 0; i < d.x.length; i++) at.add(d.x[i] + ',' + d.y[i]); for (const i of r.toggles) if (i >= d.x.length) n++; return !n && at.size === d.x.length && d.x.length === 3721 && d.x.every((x, i) => x >= 0 && x <= d.die[0] && d.y[i] >= 0 && d.y[i] <= d.die[1]); }), 'the die: 3,721 memories, each in its own place, every change has one');
  check(!p.errors.length, 'no errors ' + p.errors);
});
const only = process.env.ONLY && process.env.ONLY.split(','), todo = parts.filter(q => !only || only.some(n => q.name.startsWith(n)));
await Promise.all(Array.from({ length: 4 }, async () => {
  for (let q; (q = todo.shift());) {
    const lines = [], t0 = Date.now();
    await here.run(lines, () => q.run().catch(e => check(false, `${q.name} stopped: ${e.message.slice(0, 600)}`)));
    console.log(`--- ${q.name} (${((Date.now() - t0) / 1000).toFixed(0)} s)\n${lines.join('\n')}`);
  }
}));
await browser.close();
console.log(bad ? `${bad} of ${count} FAILED` : `ALL ${count} CHECKS PASSED`);
process.exit(bad ? 1 : 0);

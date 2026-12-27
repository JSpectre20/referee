// SPDX-License-Identifier: Apache-2.0
// The finished page in a real browser, used the way a visitor would.
//   CHROME=/path/to/chrome PLAYWRIGHT=/path/to/playwright-core/index.mjs node demo/test/page.mjs [screenshot folder]
const { chromium } = await import(process.env.PLAYWRIGHT || 'playwright-core');
import fs from 'fs';
const page = new URL('../dist/referee-demo.html', import.meta.url).href, shots = process.argv[2];
let bad = 0;
const check = (ok, what) => { console.log(ok ? 'ok    ' : 'FAILED', what); if (!ok) bad++; };
const browser = await chromium.launch({ executablePath: process.env.CHROME });
async function open(width, height, extra = {}, hash = '') {
  const c = await browser.newContext({ viewport: { width, height }, offline: true, ...extra }), p = await c.newPage();
  p.errors = [];
  p.on('pageerror', e => p.errors.push(e.message)); p.on('console', m => m.type() === 'error' && p.errors.push(m.text()));
  p.on('request', r => /^https?:/.test(r.url()) && p.errors.push('asked the network for ' + r.url()));
  await p.goto(page + hash);
  await p.waitForFunction(() => document.documentElement.dataset.ready, null, { timeout: 20000 });
  p.shot = async n => shots && p.screenshot({ path: `${shots}/${n}.png` });
  return p;
}
const text = (p, q) => p.locator(q).innerText();
const word = p => p.evaluate(() => document.getElementById('word').innerText.replace(/\s+/g, ' ').toUpperCase());
async function drag(p, q, dx) {
  const b = await p.locator(q).boundingBox(), x = b.x + b.width / 2, y = b.y + b.height / 2;
  await p.mouse.move(x, y); await p.mouse.down();
  for (let k = 1; k <= 12; k++) await p.mouse.move(x + dx * k / 12, y);
  await p.mouse.up(); await p.waitForTimeout(350);
}

{ // the call
  const p = await open(1440, 900, { reducedMotion: 'reduce' });
  check(await word(p) === 'CAN’T TELL' && /Wrong/.test(await text(p, '#other')), 'opens on 247 ns: the chip can’t tell, the other checker is wrong');
  await drag(p, '#wire .grab[aria-label^=End] .ring', 300); await p.shot('pass');
  check(await word(p) === 'PASS', 'pulled long: PASS');
  await p.waitForFunction(() => location.hash.startsWith('#pulse='), null, { timeout: 3000 }).catch(() => {}); check(p.url().includes('#pulse='), 'the address holds the state');
  const url = p.url();
  await drag(p, '#wire .grab[aria-label^=End] .ring', -440); await p.shot('violation');
  check(await word(p) === 'VIOLATION', 'pulled short: VIOLATION');
  await drag(p, '#wire .grab[aria-label^=Short] .ring', -170);
  const lim = await p.evaluate(() => call.limit); check(await word(p) !== 'VIOLATION' && lim < 250, 'an easier rule changes the answer: ' + await word(p) + ' at ' + lim + ' ns');
  check(/catch it out/.test(await text(p, '#dare')) && /Referee 0/.test(await text(p, '#dare')), await text(p, '#dare'));
  await p.locator('#wire .grab[aria-label^=End]').focus();
  for (let k = 0; k < 12; k++) await p.keyboard.press('PageUp');
  await p.waitForTimeout(300); check(await word(p) === 'PASS', 'the keyboard does the same');
  // the chip's answer at every nanosecond against the truth
  const r = await p.evaluate(async () => { let wrong = 0, n = 0; for (let w = 105; w < 560; w += .5) { const q = await chip.ask('pulse', { limit: call.data.first, rise: .25, fall: .25 + w / NS }); n++; if (q.verdict === 1 && w < 250 || q.verdict === 2 && w >= 250) wrong++; } return [n, wrong]; });
  check(r[1] === 0, `${r[0]} lengths through the page: ${r[1]} wrong`);
  check(!p.errors.length, 'no errors ' + p.errors);
  const q = await open(1440, 900, { reducedMotion: 'reduce' }, url.slice(url.indexOf('#')));
  check(await word(q) === 'PASS', 'a shared address opens the same pulse');
}
{ // why
  const p = await open(1440, 900, { reducedMotion: 'reduce' });
  await p.locator('#twins').scrollIntoViewIfNeeded(); await p.waitForTimeout(300);
  check(/third answer/.test(await text(p, '#twinsay')), 'the twins agree');
  await drag(p, '#twins .grab[aria-label="End of pulse B"] .ring', 60);
  check(/against 16/.test(await text(p, '#twinsay')) && /inside its margin/.test(await text(p, '#twinsay')), 'one look more: ' + await text(p, '#twinsay'));
  await drag(p, '#twins .grab[aria-label="End of pulse A"] .ring', -300);
  check(/certain/.test(await text(p, '#twinsay')), 'far enough: ' + await text(p, '#twinsay'));
  await p.locator('#lots').scrollIntoViewIfNeeded(); await p.waitForTimeout(1200);
  await p.click('#lots'); await p.waitForFunction(() => race.n >= 11000 && !race.busy, null, { timeout: 20000 });
  const [w0, w1, n] = await p.evaluate(() => [...race.wrong, race.n]);
  check(w0 === 0 && w1 > 100, `${n} random pulses: chip ${w0} wrong, yes-or-no checker ${w1} wrong`); await p.shot('race');
  check(!p.errors.length, 'no errors ' + p.errors);
}
{ // the stage
  const p = await open(1440, 900, { reducedMotion: 'reduce' });
  const settle = async id => { await p.waitForFunction(i => stage.r && stage.r.id === i && !stage.fresh, id, { timeout: 20000 }); await p.waitForTimeout(120); };
  await p.locator('.stage').scrollIntoViewIfNeeded(); await settle('uart');
  await p.fill('#says-in', 'Referee'); await p.waitForTimeout(700);
  check((await p.evaluate(() => stage.text.map(t => String.fromCharCode(t[4])).join(''))) === 'Referee', 'typed text comes out of the wire');
  // cut the second stop bit short with the mouse
  const at = await p.evaluate(() => { const s = stage, e = s.edges.TX, k = 4, b = document.getElementById('scope').getBoundingClientRect(), [t, u] = s.lane(0); return { x: b.left + s.x(e[k]), y: b.top + (t + u) / 2, before: s.r.judged.filter(j => j.verdict === 2).length }; });
  await p.mouse.move(at.x, at.y); await p.waitForTimeout(60); await p.shot('hover'); await p.mouse.down();
  for (let k = 1; k < 5; k++) { await p.mouse.move(at.x + 2 * k, at.y); await p.waitForTimeout(30); }
  await p.mouse.up(); await p.waitForTimeout(500); await p.shot('pulled');
  const viol = await p.evaluate(() => stage.r.judged.filter(j => j.verdict === 2).length);
  check(at.before === 0 && viol > 0, `an edge pulled by hand: ${viol} violation(s)`);
  check(/“Referee”. Nothing wrong/.test(await text(p, '#rdec')) && /Violation: .* too short/.test(await text(p, '#rref')) && await p.evaluate(() => document.getElementById('speak').dataset.verdict === '2'), `the ruling: ${(await text(p, '#rdec')).replace('\n', ': ')} | ${(await text(p, '#rref')).replace('\n', ': ')}`);
  const shared = p.url().slice(p.url().indexOf('#'));
  { const q = await open(1440, 900, { reducedMotion: 'reduce' }, shared); await q.waitForFunction(() => stage.r && !stage.fresh && !document.getElementById('ruling').hidden, null, { timeout: 15000 });
    check(await q.evaluate(() => stage.r.judged.some(j => j.verdict === 2) && stage.word() === 'Referee'), 'the address brings back the text and the pulled edge: ' + shared); await q.context().close(); }
  { const [d] = await Promise.all([p.waitForEvent('download'), p.click('#vcd')]), v = fs.readFileSync(await d.path(), 'utf8');
    check(/\$enddefinitions/.test(v) && /b10 /.test(v), `${d.suggestedFilename()}: ${v.split('\n').length} lines, the violation in it`); }
  await p.click('#undo'); await p.waitForTimeout(400);
  check(await p.evaluate(() => !document.getElementById('speak').dataset.verdict), 'the colour goes with it');
  check(await p.evaluate(() => !stage.r.judged.some(j => j.verdict === 2)), 'put back: no violation');
  await p.click('#break'); await p.waitForFunction(() => stage.patches.length && !stage.drag); await p.waitForTimeout(500); await p.shot('broken');
  check(await p.evaluate(() => stage.r.judged.some(j => j.verdict === 2)), 'one click breaks an edge: ' + (await text(p, '#rref')).replace('\n', ': ') + ', decoder: ' + (await text(p, '#rdec')).split('\n')[1]);
  const ids = await p.evaluate(() => stage.list.map(s => s.id));
  for (const id of ids) {
    await p.click('#p-' + id); await settle(id);
    const r = await p.evaluate(() => ({ v: stage.r.judged.reduce((a, j) => (a[j.verdict]++, a), [0, 0, 0]), stuck: stage.r.stuck, lost: stage.r.lost, line: document.getElementById('line').innerText, code: stage.lit.every(n => n > 0), same: JSON.stringify(stage.r.counts) === JSON.stringify(stage.s.expect.counts) || !!stage.custom }));
    check(r.v[1] && !r.v[2] && !r.stuck && !r.lost && r.code && r.same, `${id}: ${r.v[1]} pass, ${r.v[0]} can’t tell`);
    await p.click('#break');
    await p.waitForFunction(() => stage.r.judged.some(j => j.verdict === 2) || /cannot be sure/.test(document.getElementById('line').innerText), null, { timeout: 15000 });
    const b = await p.evaluate(() => stage.r.judged.filter(j => j.verdict === 2).length);
    check(b || ['hdlc', 'qspi'].includes(id), `${id}: broken on request, ${b} violation(s)`);
    if (b) check(await p.evaluate(() => {  // the headline, the sentence and the colour tell the same story
      const j = stage.ruled, q = stage.rules[j.row], off = Math.abs((j.y - j.x) * NS - q.ns), line = document.getElementById('line').innerText, head = document.getElementById('rref').innerText;
      return head.includes(stage.span(+off.toPrecision(2))) && line.includes(stage.limit(q)) && line.includes(stage.time(j.y - j.x)) && document.getElementById('speak').dataset.verdict === '2';
    }), `${id}: ${(await text(p, '#rref')).split('\n').pop()}`);
    await p.click(b ? '#undo' : '#fit'); await p.waitForTimeout(250);
    if (['i2c', 'ws2812', 'qspi', 'dynamixel', 'can'].includes(id)) await p.shot('p-' + id);
  }
  await p.click('#p-spi'); await settle('spi');
  for (const b of ['#next', '#next', '#next', '#late', '#late', '#late', '#in', '#out', '#fit']) { await p.click(b); await p.waitForTimeout(80); }
  await p.waitForTimeout(400); check(await p.evaluate(() => stage.patches.length === 1), 'the buttons pull an edge too'); await p.shot('buttons');
  check(!p.errors.length, 'no errors ' + p.errors);
}
{ // with motion, as most people have it: switch, press and scroll while things are playing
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
}
{ // what a tester found on 27 December: each stays fixed
  const p = await open(1440, 900), v = () => p.evaluate(() => stage.r && stage.r.judged.filter(j => j.verdict === 2).length), settle = () => p.waitForFunction(() => stage.r && !stage.fresh && !stage.drag && !stage.trying, null, { timeout: 15000 });
  await p.locator('.stage').scrollIntoViewIfNeeded(); await settle(); await p.waitForTimeout(300);
  await p.dblclick('#break'); await p.waitForTimeout(1500); check(await v() > 0, 'a double click on Break breaks it once');
  await p.click('#undo'); await p.waitForTimeout(400);
  for (const then of ['#p-spi', '#undo', '#says-in']) {
    if (then !== '#p-spi') { await p.click('#p-uart'); await settle(); }
    await p.click('#break'); await p.waitForFunction(() => stage.patches.length, null, { timeout: 5000 }); await p.waitForTimeout(150);
    if (then === '#says-in') await p.fill(then, 'Hello'); else await p.click(then);
    await p.waitForTimeout(900); await settle();
    check(await p.evaluate(() => !stage.drag && !stage.patches.length && !document.getElementById('speak').dataset.verdict), `${then} in the middle of a break leaves a clean stage`);
  }
  check(!p.errors.length, 'no errors ' + p.errors);
  const at = async (hash, w = 1440, h = 900, more = {}) => { const q = await open(w, h, { reducedMotion: 'reduce', ...more }, hash); await q.waitForFunction(() => stage.r && !stage.fresh, null, { timeout: 15000 }); await q.waitForTimeout(500); return q; };
  let q = await at('#can?pull=can.16242.16479');
  check(await q.evaluate(() => document.getElementById('speak').dataset.verdict === 'none' && !stage.r.judged.some(j => j.verdict !== 1)), 'fewer intervals to judge is not called a verdict: ' + (await text(q, '#rref')).split('\n').pop());
  q = await at('#usb_ls?pull=D%2B.7374.7450'); check(await q.evaluate(() => stage.patches.length === 1 && location.hash.includes('usb_ls')), 'a USB link keeps its pull');
  q = await at('#uart?pull=TX.5742.6162_TX.5221.6092'); check(await q.evaluate(() => stage.edges.TX.includes(6162) || stage.patches.length === 2), 'two pulls close together');
  await q.evaluate(() => { stage.patches = [{ net: 'TX', from: 5742, to: 6162 }, { net: 'TX', from: 5221, to: 6092 }]; stage.again(true); }); await q.waitForTimeout(400);
  check(await q.evaluate(() => stage.edges.TX.includes(6162) && stage.edges.TX.includes(6092)), 'pulls that pass each other’s old places both hold');
  q = await at('#ws2812?say=FFFFFF-000000'); check(await q.evaluate(() => /LED 1: red FF, green FF, blue FF/.test(stage.text.map(t => t[2]).join()) && stage.typed === 'ffffff-000000'), 'colours come with the address');
  for (const bad of ['#pulse=1.2.3,250', '#pulse=abc', '#pulse=300,99999', '#uart?say=%F0%9F%98%80&pull=TX.1.99999999_X.2.3_TX.x.y', '#i2c?say=zz', '#uart?say=' + 'a'.repeat(5000), '#%00<img src=x onerror=alert(1)>']) {
    q = await at(bad); check(!q.errors.length && await q.evaluate(() => !document.body.innerText.includes('NaN') && call.i >= 14 && call.i <= 80 && !document.querySelector('img')), 'a bad address does no harm: ' + bad.slice(0, 60) + ' ' + q.errors); await q.context().close();
  }
  for (const h of ['#pulse=500,250', '#pulse=300,500']) { q = await at(h, 390, 844, { hasTouch: true });
    check(await q.evaluate(() => [...document.querySelectorAll('#wire .ring')].every(r => { const b = r.getBoundingClientRect(); return b.left >= 0 && b.right <= innerWidth; })), h + ' on a phone: both handles on the screen'); }
  // a finger that scrolls does not edit; one that moves sideways does
  q = await at('#uart', 390, 844, { hasTouch: true, isMobile: true });
  const cdp = await q.context().newCDPSession(q), edge = await q.evaluate(() => { const b = document.getElementById('scope').getBoundingClientRect(), [t, u] = stage.lane(0), e = stage.edges.TX.find(x => stage.x(x) > stage.gut + 60); return [b.left + stage.x(e), b.top + (t + u) / 2]; });
  const swipe = async (dx, dy) => { const f = (type, x, y) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] }); await f('touchStart', ...edge); for (let k = 1; k <= 10; k++) { await f('touchMove', edge[0] + dx * k / 10, edge[1] + dy * k / 10); await q.waitForTimeout(16); } await f('touchEnd'); await q.waitForTimeout(500); };
  const y0 = await q.evaluate(() => scrollY); await swipe(12, -170);
  check(await q.evaluate(y => scrollY !== y && !stage.patches.length, y0), 'a finger that scrolls over the waves changes nothing');
  await q.evaluate(y => scrollTo(0, y), y0); await q.waitForTimeout(300); await swipe(24, 2);
  check(await q.evaluate(() => stage.patches.length === 1), 'a finger that moves an edge sideways pulls it'); check(!q.errors.length, 'no errors ' + q.errors);
}
for (const [w, h] of [[1920, 1080], [1024, 768], [820, 1180], [390, 844], [360, 640]]) {
  const p = await open(w, h, { reducedMotion: 'reduce', hasTouch: w < 900 });
  for (const id of ['why', 'speak', 'die', 'proof']) { await p.evaluate(i => document.getElementById(i).scrollIntoView(), id); await p.waitForTimeout(150); }
  const o = await p.evaluate(() => ({ over: document.documentElement.scrollWidth - innerWidth, hero: document.getElementById('call').offsetHeight - innerHeight }));
  check(o.over <= 0 && !p.errors.length, `${w} x ${h}: nothing sticks out, no errors ${p.errors}`);
  if (shots) { await p.evaluate(() => scrollTo(0, 0)); await p.waitForTimeout(200); await p.shot(`hero-${w}`); await p.screenshot({ path: `${shots}/full-${w}.png`, fullPage: true }); }
  if (w >= 1024) check(o.hero <= 2, `${w} x ${h}: the call fits the screen (${o.hero} px over)`);
  await p.context().close();
}
await browser.close();
console.log(bad ? `${bad} FAILED` : 'ALL CHECKS PASSED');
process.exit(bad ? 1 : 0);

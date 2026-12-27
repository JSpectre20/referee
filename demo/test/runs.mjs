// SPDX-License-Identifier: Apache-2.0
// The page's chip (WebAssembly, driven by web/engine.js) against the runs that demo/tools/scenarios.py checked with the
// repository's own decoders, and against the truth on a few hundred thousand pulses.   node demo/test/runs.mjs
import fs from 'fs';
import { createRequire } from 'module';
import { spawn } from 'child_process';
const require = createRequire(import.meta.url), here = new URL('..', import.meta.url).pathname;
const { Bench, NS, realPulse } = require(here + 'web/engine.js');
const data = JSON.parse(fs.readFileSync(here + 'build/data.json')), wasm = new WebAssembly.Module(fs.readFileSync(here + 'build/chip.wasm'));
const only = process.argv[2];
if (!only) {  // four parts that do not depend on each other, side by side
  const run = part => new Promise(done => { let out = ''; const p = spawn(process.execPath, [new URL(import.meta.url).pathname, part]); for (const s of [p.stdout, p.stderr]) s.on('data', d => { out += d; }); p.on('close', code => done([out, code])); });
  const all = await Promise.all(['runs', 'limits', 'ideal', 'rough'].map(run));
  all.forEach(([out]) => process.stdout.write(out));
  const failed = all.some(([out, code]) => code !== 0 || !/part passed\s*$/.test(out));
  console.log(failed ? 'FAILED' : 'ALL CHECKS PASSED');
  process.exit(failed ? 1 : 0);
}
let bad = 0;
const check = (ok, what) => { if (!ok) { bad++; console.log('  FAILED', what); } };
const b = new Bench(wasm, data);
const again = new Bench(wasm, data, b.bootState());

const fnv = a => { let h = 0x811c9dc5; for (const w of a) h = Math.imul(h ^ w, 0x01000193) >>> 0; return h; };
const drawn = { all: 0, cant: 0, edges: 0, length: 0, before: 0, long: 0 };
if (only === 'runs') for (const s of data.scenarios) {
  const t = performance.now(), r = again.play(s.id), ms = performance.now() - t;
  check(r.n === s.expect.cycles && fnv(r.pins) === s.expect.hash, `${s.id}: every pin in every cycle`);
  check(JSON.stringify(r.counts) === JSON.stringify(s.expect.counts), `${s.id}: counters ${JSON.stringify(r.counts)}`);
  check(JSON.stringify(r.out) === JSON.stringify(s.expect.out) && r.lost === 0, `${s.id}: replies`);
  const nets = Object.fromEntries(s.nets.map(n => [n.line, n])), seen = {};
  for (const j of r.judged) {
    const rule = s.rules.find(q => q.slot === j.slot);
    (seen[rule.name] ??= [0, 0, 0])[j.verdict]++; drawn.all++;
    if (!j.verdict) { drawn.cant++; continue; }
    // a PASS or VIOLATION names two edges: they must be there on the wires, exactly where the page draws them, and as far
    // apart as the chip measured. (Not looked at: a first edge from before the trace, a length past the chip's 273 us.)
    for (const [e, at] of [[rule.from, j.x], [rule.to, j.y]]) {
      if (at <= 0) { drawn.before++; continue; }
      const [line, dir] = e.split(' '), bit = 8 + nets[line].bit, lv = r.pins[at] >> bit & 1, was = r.pins[at - 1] >> bit & 1;
      drawn.edges++; check(lv !== was && (dir === 'any' || lv === +(dir === 'rise')), `${s.id} ${rule.name} at ${j.at}: no ${e} at ${at}`);
    }
    if (j.m === 8192) { drawn.long++; check(j.y - j.x > 16000, `${s.id} ${rule.name}: called long, drawn ${j.y - j.x}`); } else { drawn.length++; check(j.y - j.x === j.m, `${s.id} ${rule.name}: ${j.y - j.x} drawn, ${j.m} measured`); }
    const ns = (j.y - j.x) * NS, slack = 2.01 * NS;  // and the verdict must be right for what is drawn
    check(rule.kind === 'min' ? (j.verdict === 1 ? ns > rule.ns - slack : ns < rule.ns + slack) : (j.verdict === 1 ? ns < rule.ns + slack : ns > rule.ns - slack), `${s.id} ${rule.name}: ${ns} ns called ${j.verdict}`);
  }
  // each verdict by its kind, as the chip's own counters have it (they run on for a moment after the trace)
  for (const [name, [cant, pass, viol]] of Object.entries(seen)) { const c = r.counts[name]; check(viol === c.viol && pass <= c.pass && cant <= c.indet && c.pass + c.indet - pass - cant <= 40, `${s.id} ${name}: drawn ${[pass, viol, cant]}, counted ${JSON.stringify(c)}`); }
  console.log(s.id.padEnd(10), String(r.n).padStart(7), 'cycles', String(r.judged.length).padStart(4), 'verdicts', ms.toFixed(0).padStart(5), 'ms', r.words, 'words loaded');
}
if (only === 'runs') { console.log(`${drawn.all} verdicts drawn: ${drawn.cant} can't tell, ${drawn.all - drawn.cant} PASS; ${drawn.edges} of their edges on the wires (${drawn.before} from before the trace), ${drawn.length} lengths exact, ${drawn.long} past the chip's range`); check(drawn.all > 2500 && drawn.edges > 5000, 'enough verdicts looked at'); }
if (only === 'limits') {
// one pulse, one limit: 250 ns = 15 clocks
const A = again.pulse(data.pulse.first, 0.75, 15.25), B = again.pulse(data.pulse.first, 0.25, 15.75);
check(A.samples === 15 && B.samples === 15 && !A.verdict && !B.verdict, 'the twin pulses');
// every limit that the visitor can drag to is really that limit: the answers change where they must, all the way along
const span = [[1e9, -1e9], [1e9, -1e9]], widen = (k, v) => { span[k][0] = Math.min(span[k][0], v); span[k][1] = Math.max(span[k][1], v); };
data.pulse.limits.forEach(({ ns }, i) => {
  const from = Math.max(ns - 60, 105), z = again.zones(i, from / NS, (ns + 90) / NS), viol = z.filter(q => q[1] === 2), pass = z.filter(q => q[1] === 1);  // (under 100 ns any pulse may be a spike: can't tell)
  const end = viol.length ? viol.at(-1)[0] : 0;
  check(pass.length && (viol.length || ns < 155) && z.every(([w, v]) => v === (w <= end ? 2 : w >= pass[0][0] ? 1 : 0)), `${ns} ns: violation, can't tell, pass, in this order`);
  if (viol.length) widen(0, end * NS - ns); if (pass.length) widen(1, pass[0][0] * NS - ns);
});
console.log(`${data.pulse.limits.length} limits: VIOLATION up to ${span[0].map(v => v.toFixed(1)).join(' .. ')} ns, PASS from ${span[1].map(v => v.toFixed(1)).join(' .. ')} ns of the limit`);
check(span[0][0] > -46 && span[0][1] < -26 && span[1][0] > 46 && span[1][1] < 65, 'the margins around every limit are the ones of this bus');
}
// no wrong verdict, any limit, any phase: on the ideal wire of the first screen and on the wires of the thousand calls
let seed = 7; const rnd = () => (seed = Math.imul(seed, 1103515245) + 12345 >>> 0) / 2 ** 32, told = [];
for (const real of only === 'ideal' ? [false] : only === 'rough' ? [true] : []) {
  let wrong = 0, n = 0, low = 0, high = 0, cant = 0;
  for (let i = 0; i < data.pulse.limits.length; i++) {
    const lim = data.pulse.limits[i].ns / NS, w = [], r = [], f = [], N = i % 9 ? 1000 : 4000;
    for (let k = 0; k < N; k++) {
      w.push(lim > 14 ? lim - 6 + rnd() * 14 : 8 + rnd() * 20);
      const p = rnd(), e = real ? realPulse(w[k], p, rnd) : [p, p + w[k]];
      r.push(e[0]); f.push(e[1]);
    }
    const q = again.many(i, r, f, 70), c = [0, 0, 0];
    q.verdicts.forEach((v, k) => { n++; c[v]++; if (!v) cant++; if (v === 1 && w[k] < lim || v === 2 && w[k] >= lim) wrong++; const yes = q.counts[k] >= lim - 1e-9; if (yes && w[k] < lim) low++; if (!yes && w[k] >= lim) high++; });
    check(q.stats.pass === c[1] && q.stats.viol === c[2] && q.stats.indet === c[0], `${data.pulse.limits[i].ns} ns: read ${c}, the chip counted ${JSON.stringify(q.stats)}`);
    check(c[1] > N / 7 && (lim < 14 || c[2] > N / 7), `${data.pulse.limits[i].ns} ns: it does answer (${c})`);
  }
  check(wrong === 0, `${wrong} wrong verdicts`);
  told.push(`${n} pulses near 101 limits, ${real ? 'realistic' : 'ideal'} wire: chip ${wrong} wrong (${cant} can't tell), a sample counter ${low} wrong yes, ${high} wrong no`);
}
told.forEach(t => console.log(t));
console.log(bad ? `${bad} FAILED in ${only}` : `${only}: this part passed`);
process.exit(bad ? 1 : 0);

// SPDX-License-Identifier: Apache-2.0
// The page's chip (WebAssembly, driven by web/engine.js) against the runs demo/tools/scenarios.py checked with the
// repository's own decoders, and against the repository's published experiments.   node demo/test/runs.mjs
import fs from 'fs';
import { createRequire } from 'module';
const require = createRequire(import.meta.url), here = new URL('..', import.meta.url).pathname;
const { Bench, NS, realPulse } = require(here + 'web/engine.js');
const data = JSON.parse(fs.readFileSync(here + 'build/data.json')), wasm = new WebAssembly.Module(fs.readFileSync(here + 'build/chip.wasm'));
let bad = 0;
const check = (ok, what) => { if (!ok) { bad++; console.log('  FAILED', what); } };
const b = new Bench(wasm, data);
const again = new Bench(wasm, data, b.bootState());

const fnv = a => { let h = 0x811c9dc5; for (const w of a) h = Math.imul(h ^ w, 0x01000193) >>> 0; return h; };
let verdicts = 0;
for (const s of data.scenarios) {
  const t = performance.now(), r = again.play(s.id), ms = performance.now() - t;
  check(r.n === s.expect.cycles && fnv(r.pins) === s.expect.hash, `${s.id}: every pin in every cycle`);
  check(JSON.stringify(r.counts) === JSON.stringify(s.expect.counts), `${s.id}: counters ${JSON.stringify(r.counts)}`);
  check(JSON.stringify(r.out) === JSON.stringify(s.expect.out) && r.lost === 0, `${s.id}: replies`);
  // every verdict names two edges: they must be there on the wires, exactly where the page will draw them
  for (const j of r.judged) {
    const rule = s.rules.find(q => q.slot === j.slot), nets = Object.fromEntries(s.nets.map(n => [n.line, n]));
    for (const [e, at] of [[rule.from, j.x], [rule.to, j.y]]) {
      const [line, dir] = e.split(' '), bit = 8 + nets[line].bit, lv = at > 0 ? r.pins[at] >> bit & 1 : -1, was = at > 0 ? r.pins[at - 1] >> bit & 1 : -1;
      if (j.verdict && at > 0) check(lv !== was && (dir === 'any' || lv === +(dir === 'rise')), `${s.id} ${rule.name} at ${j.at}: no ${e} at ${at}`);
    }
    if (j.verdict && j.m !== 8192) check(j.y - j.x === j.m, `${s.id} ${rule.name}: ${j.y - j.x} drawn, ${j.m} measured`);
    verdicts++;
  }
  console.log(s.id.padEnd(10), String(r.n).padStart(7), 'cycles', String(r.judged.length).padStart(4), 'verdicts', ms.toFixed(0).padStart(5), 'ms', r.words, 'words loaded');
}
// one pulse, one limit: 250 ns = 15 clocks
const say = ['CANT', 'PASS', 'VIOL'], A = again.pulse(data.pulse.first, 0.75, 15.25), B = again.pulse(data.pulse.first, 0.25, 15.75);
check(A.samples === 15 && B.samples === 15 && !A.verdict && !B.verdict, 'the twin pulses');
const z = again.zones(data.pulse.first, 6, 24);
let last; for (const [w, v] of z) if (v !== last) { console.log((w * NS).toFixed(1), 'ns', say[v]); last = v; }
// no wrong verdict, any limit, any phase: on the ideal wire of the first screen and on the wires of the thousand calls
let seed = 7; const rnd = () => (seed = Math.imul(seed, 1103515245) + 12345 >>> 0) / 2 ** 32, told = [];
for (const real of [false, true]) {
  let wrong = 0, n = 0, low = 0, high = 0, cant = 0;
  for (let i = 0; i < data.pulse.limits.length; i += 9) {
    const lim = data.pulse.limits[i].ns / NS, w = [], r = [], f = [];
    for (let k = 0; k < 4000; k++) {
      w.push(lim > 14 ? lim - 6 + rnd() * 14 : 8 + rnd() * 20);
      const p = rnd(), e = real ? realPulse(w[k], p, rnd) : [p, p + w[k]];
      r.push(e[0]); f.push(e[1]);
    }
    const q = again.many(i, r, f, 70);
    q.verdicts.forEach((v, k) => { n++; if (!v) cant++; if (v === 1 && w[k] < lim || v === 2 && w[k] >= lim) wrong++; const yes = q.counts[k] >= lim - 1e-9; if (yes && w[k] < lim) low++; if (!yes && w[k] >= lim) high++; });
    check(q.stats.pass + q.stats.viol + q.stats.indet === 4000, 'every pulse counted by the chip');
  }
  check(wrong === 0, `${wrong} wrong verdicts`);
  told.push(`${n} pulses near 12 limits, ${real ? 'realistic' : 'ideal'} wire: chip ${wrong} wrong (${cant} can't tell), a sample counter ${low} wrong yes, ${high} wrong no`);
}
told.forEach(t => console.log(t));
console.log(`${verdicts} verdicts drawn on real edges`);
console.log(bad ? `${bad} FAILED` : 'ALL CHECKS PASSED');
process.exit(bad ? 1 : 0);

// SPDX-License-Identifier: Apache-2.0
// The chip lives in this worker, so that the page never waits for it.
'use strict';
let bench;
const api = {
  boot: async ({ wasm, data, boot }) => {
    bench = new Bench(await WebAssembly.compile(wasm), data, boot);
    return true;
  },
  pulse: ({ limit, rise, fall }) => bench.pulse(limit, rise, fall),
  zones: ({ limit, from, to, step }) => bench.zones(limit, from, to, step),
  // (widths and phases in clocks; the wire is made here, the chip sees only its samples)
  many: ({ limit, widths, phases, period }) => {
    const at = widths.map((w, k) => realPulse(w, phases[k], Math.random));
    return bench.many(limit, at.map(e => e[0]), at.map(e => e[1]), period);
  },
  play: ({ id, options }) => bench.play(id, options),
};
async function handle({ n, f, a }, reply) {
  try {
    const t = performance.now(), r = await api[f](a);
    reply({ n, r, ms: performance.now() - t });
  } catch (e) { reply({ n, error: String(e && e.message || e) }); }
}
if (typeof WorkerGlobalScope !== 'undefined' && self instanceof WorkerGlobalScope) onmessage = e => handle(e.data, r => postMessage(r));

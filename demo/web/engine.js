// SPDX-License-Identifier: Apache-2.0
// Talks to the chip (chip.wasm) the way a computer would: four-byte commands over its serial port.
// Runs in the page's worker, and in Node for the tests. No verdict is decided here.
'use strict';

const ACK = 0x06, FAST = 20, SETTLE = 640;
const HZ = 60e6, NS = 1e9 / HZ;
// From a pin changing to the chip's time stamp of it: the pin's cycle = (cycle of the verdict) - age - EDGE.
const EDGE = 2;

function crc16(words) {  // CRC-16/CCITT-FALSE, as tools/refasm.py
  let c = 0xffff;
  for (const w of words) for (const b of [w >> 8, w & 255]) {
    c ^= b << 8;
    for (let k = 0; k < 8; k++) c = c & 0x8000 ? (c << 1 ^ 0x1021) & 0xffff : c << 1 & 0xffff;
  }
  return c;
}
const unrle = a => a.flatMap(x => Array.isArray(x) ? Array(x[0]).fill(x[1]) : [x]);

class Chip {
  constructor(module) {
    const imports = {};
    for (const i of WebAssembly.Module.imports(module)) (imports[i.module] ??= {})[i.name] = () => 0;
    this.x = new WebAssembly.Instance(module, imports).exports;
    this.x._initialize?.();
    this.x.chip_init();
    this.image = null;
    this.sent = 0;
  }
  ask(a, b = 0, c = 0, d = 0) {
    const r = this.x.cmd(a, b, c, d) >>> 0;
    this.sent++;
    if (r === 0xffffffff) throw new Error('the chip did not answer');
    return { ok: r >>> 8 === ACK, data: r & 255 };
  }
  must(...b) {
    const r = this.ask(...b);
    if (!r.ok) throw new Error('the chip refused ' + b.map(v => v.toString(16)).join(' '));
    return r.data;
  }
  fast() { this.must(0x42, 0, FAST); this.x.set_div(FAST); this.x.run(200); return this.must(0x49); }
  // Write only the words that differ from what the chip holds, then the checksums it will test before it runs.
  load(glob, imgs) {
    for (const e of [0, 1]) this.must(0x52, e, 0);
    const old = this.image;
    let n = 0;
    glob.forEach((w, a) => { if (!old || w !== old.glob[a]) { this.must(0x47, a, w >> 8, w & 255); n++; } });
    imgs.forEach((img, e) => {
      let bank = 0;
      img.forEach((w, a) => {
        if (old && w === old.imgs[e][a]) return;
        if (a >> 8 !== bank) this.must(0x48, e, 1, bank = a >> 8);
        this.must(e ? 0x77 : 0x57, a & 255, w >> 8, w & 255);
        n++;
      });
      if (bank) this.must(0x48, e, 1, 0);
    });
    [glob, ...imgs].forEach((words, sel) => { const c = crc16(words); this.must(0x43, sel, c >> 8, c & 255); });
    this.image = { glob: glob.slice(), imgs: imgs.map(i => i.slice()) };
    return n;
  }
  run(e) { if (!this.ask(0x52, e, 1).ok) throw new Error('RUN refused'); }
  stats(slot) {
    this.must(0x53, 0, slot);
    const w = i => this.must(0x73, 0, i, 1) << 8 | this.must(0x73, 0, i, 0);
    return { pass: w(0), viol: w(1), indet: w(2), poisoned: w(5) };
  }
  clear() { for (let s = 0; s < 16; s++) this.must(0x5a, 0, s); this.must(0x4c, 0, 1); }
  u32(p, n) { return new Uint32Array(this.x.memory.buffer, p, n); }
  pins() { return this.u32(this.x.trace_pins(), this.x.trace_len()); }
  judged(start) {
    const n = this.x.judged_len(), a = new Int32Array(this.x.memory.buffer, this.x.trace_judged(), 8 * n), out = [];
    for (let i = 0; i < n; i++) {
      const [cycle, slot, verdict, m, xa, ya, flags] = a.subarray(8 * i, 8 * i + 7);
      out.push({ at: cycle - start, slot, verdict, m, x: cycle - xa - EDGE - start, y: cycle - ya - EDGE - start, flags });
    }
    return out;
  }
}

// ---------------------------------------------------------------------------------------------------- one pulse

// Sampled levels, one per clock: the chip's input flip-flop sees the wire as it is just before each tick.
// An edge exactly on a tick counts as after it (docs/results/identical_observations.md).
function sample(edges, n) {  // edges: [[time in clocks, level], ...] in order
  const out = new Uint8Array(n);
  let k = 0, lv = 0;
  for (let t = 0; t < n; t++) {
    while (k < edges.length && edges[k][0] < t) lv = edges[k++][1];
    out[t] = lv;
  }
  return out;
}

class Bench {
  constructor(module, data, booted) {
    this.data = data;
    this.c = new Chip(module);
    this.limit = null;
    this.playing = null;
    if (booted) {  // the state after loading the first program over the serial port, saved when the page was built
      new Uint8Array(this.c.x.memory.buffer, this.c.x.saved_block(0), booted.length).set(booted);
      this.c.x.load(0);
      this.c.image = this.pulseImage(data.pulse.first);
    } else {
      if (this.c.fast() !== 0x52) throw new Error('this is not a Referee');
      const img = this.pulseImage(data.pulse.first);
      this.c.load(img.glob, img.imgs);
      this.c.x.save(0);
    }
    this.limit = data.pulse.first;
  }
  bootState() { return new Uint8Array(this.c.x.memory.buffer, this.c.x.saved_block(0), this.c.x.saved_size()).slice(); }

  pulseImage(i) {
    const p = this.data.pulse, img = unrle(p.img);
    for (const [a, w] of p.limits[i].d) img[a] = w;
    return { glob: p.glob.slice(), imgs: [img, unrle(this.data.scenarios[0].imgs[1])] };  // (the Player holds the UART program: not running)
  }
  // The Referee alone, watching ui_in[4], with this limit.
  usePulse(i) {
    if (this.playing === null && this.limit === i && this.ready) { this.c.x.load(2); return 0; }
    this.quiet();
    const img = this.pulseImage(i), n = this.c.load(img.glob, img.imgs);
    this.c.clear();
    this.c.x.set_ui(0xe0);
    this.c.run(0);
    this.c.x.run(SETTLE);
    this.c.x.save(2);
    this.playing = null; this.limit = i; this.ready = true;
    return n;
  }
  quiet() {
    const x = this.c.x;
    x.trace_stop(); x.ext_clear(); x.patch_clear(); x.target(0, 0, 0, 0); x.set_pull(0xff); x.set_ui(0xf0);
  }
  playWire(levels, trace) {
    const x = this.c.x, buf = new Uint8Array(x.memory.buffer, x.play_buffer(), levels.length);
    for (let t = 0; t < levels.length; t++) buf[t] = 0xe0 | levels[t] << 4;
    if (trace) x.trace_start(1);
    x.play(levels.length);
    if (trace) x.trace_stop();
  }
  // One pulse: rise and fall in clocks (fractions allowed). What did the chip say?
  pulse(i, rise, fall) {
    const words = this.usePulse(i);
    const lead = 20, n = Math.ceil(fall) + lead + 60, start = this.c.x.cycles() >>> 0;
    const lv = sample([[rise + lead, 1], [fall + lead, 0]], n);
    this.playWire(lv, true);
    const [j] = this.c.judged(start);
    if (!j) throw new Error('the chip gave no verdict');  // (never seen; the page must not make one up)
    return { words, verdict: j.verdict, m: j.m, samples: lv.reduce((a, b) => a + b, 0) };
  }
  // What the chip answers at every width, in steps of an eighth of a clock.
  zones(i, from, to, step = 0.125, phase = 0.25) {
    const out = [];
    for (let w = from; w <= to; w += step) out.push([w, this.pulse(i, phase, phase + w).verdict]);
    return out;
  }
  // Many pulses in one go, one a period. One verdict each, in order.
  // rises, falls: when the chip's pad switches, in clocks after the start of each period.
  many(i, rises, falls, period) {
    this.usePulse(i);
    const n = rises.length, start = this.c.x.cycles() >>> 0, edges = [];
    for (let k = 0; k < n; k++) edges.push([20 + k * period + rises[k], 1], [20 + k * period + falls[k], 0]);
    const lv = sample(edges, 20 + n * period + 60);
    this.playWire(lv, true);
    const verdicts = new Uint8Array(n), counts = new Uint8Array(n);
    const js = this.c.judged(start);
    if (js.length !== n) throw new Error(`${js.length} verdicts for ${n} pulses`);
    js.forEach((j, k) => { verdicts[k] = j.verdict; });
    for (let k = 0; k < n; k++) for (let t = 20 + k * period; t < 20 + (k + 1) * period; t++) counts[k] += lv[t];
    return { verdicts, counts, cycles: lv.length, stats: this.c.stats(this.data.pulse.slot) };
  }

  // -------------------------------------------------------------------------------------------------- a protocol

  // Load a protocol pair, let the host say its lines, and return everything that happened.
  // patches: [[bit, from, to, level], ...]: the wire is forced (an edge the visitor pulled).
  play(id, { actions, patches = [], flops = false } = {}) {
    const s = this.data.scenarios.find(q => q.id === id), c = this.c, x = c.x;
    let words = 0;
    if (this.playing !== id) {
      // (from the same saved state every time: the chip remembers when each wire last moved, so a run would
      // otherwise depend a little on the protocol before it)
      x.load(0);
      c.image = this.pulseImage(this.data.pulse.first);
      this.quiet();
      x.set_pull(s.pull);
      words = c.load(s.glob, s.imgs.map(unrle));
      c.clear();
      if (s.target) x.target(1, ...s.target);
      x.save(1);
      this.playing = id; this.ready = false;
    }
    x.load(1);
    x.ext_clear(); x.patch_clear();
    x.set_cycle(0);
    for (const e of s.ext) x.ext_add(...e);
    let start = 0;
    const out = [], list = actions || s.actions, marks = [];
    // the trace starts at a cycle that is the same in every run, so a patch can be given in trace cycles
    for (const [k, a] of list) {
      if (k === 'run') c.run(a);
      else if (k === 'halt') c.must(0x52, a, 0);
      else if (k === 'wait') x.run(a);
      else if (k === 'push') { marks.push([(x.cycles() >>> 0) - start, a]); for (let t = 0; !c.ask(0x50, 1, a).ok; t++) { if (t > 4000) throw new Error('the Player stopped listening'); x.run(300); } }
      else if (k === 'pop') { let r, t = 0; while (!(r = c.ask(0x70, 1)).ok) { if (t++ > (patches.length ? 400 : 4000)) return this.finish(s, start, out, marks, words, true); x.run(300); } out.push(r.data); }
      else if (k === 'trace') {
        start = x.cycles() >>> 0;
        for (const [bit, from, to, level] of patches) x.patch_add(bit, start + from, start + to, level);
        x.trace_start(flops ? 3 : 1);
      }
    }
    return this.finish(s, start, out, marks, words, false);
  }
  finish(s, start, out, marks, words, stuck) {
    const c = this.c, x = c.x;
    x.trace_stop();
    x.patch_clear();
    const n = x.trace_len();
    const r = { id: s.id, words, stuck, out, marks, n, pins: c.pins().slice(), pcs: c.u32(x.trace_pcs(), n).slice(), judged: c.judged(start) };
    r.offsets = c.u32(x.trace_offsets(), n + 1).slice();
    r.toggles = new Uint16Array(x.memory.buffer, x.trace_toggles(), x.toggles_len()).slice();
    r.counts = {};
    for (const q of s.rules) if (q.judged) r.counts[q.name] = c.stats(q.slot);
    r.lost = c.must(0x4c, 0, 0);
    return r;
  }
}

// A pulse on a wire like the ones the rule allows for (demo/contracts/pulse.yaml), drawn as tools/sweep.py draws them: when does
// the chip's pad switch, if the wire is high for `width` by the data sheet's measure (at 70 % of the supply)? Each edge takes up to
// 5 ns, each pad switches somewhere between 24.2 % and 60.6 %, the two pads' delays differ by up to 5 ns, and a look taken in the
// last twentieth of a tick after a change may still see the old level. Times in clocks. rnd: 0 <= rnd() < 1.
function realPulse(width, phase, rnd) {
  const pad = () => ({ slope: 5 * rnd() / 0.4 / NS, at: 0.242 + rnd() * (0.606 - 0.242), delay: 5 * rnd() / NS });
  const late = t => { const n = Math.ceil(t); return n - t < 0.05 && rnd() < 0.5 ? n + 1e-6 : t; };
  const r = pad(), f = pad();
  return [late(phase + 1 + (r.at - 0.7) * r.slope + r.delay), late(phase + 1 + width + (0.7 - f.at) * f.slope + f.delay)];
}

if (typeof module !== 'undefined') module.exports = { Chip, Bench, sample, crc16, unrle, realPulse, NS, HZ, EDGE };

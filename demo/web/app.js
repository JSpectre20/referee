// SPDX-License-Identifier: Apache-2.0
// The page around the chip. Everything that says PASS, VIOLATION or CAN'T TELL here was read from the simulated chip
// (engine.js, in a worker); this file draws and asks.
'use strict';
const $ = id => document.getElementById(id);
const NS = 1000 / 60;  // one clock tick in nanoseconds
const INK = '#121315', SOFT = '#5b5f66', HAIR = '#d5d8db', STRIP = '#eef0f1';
const COLOR = ['#ffcb05', '#2cc476', '#ff5038'], WORD = ['Can’t tell', 'Pass', 'Violation'];
const calm = matchMedia('(prefers-reduced-motion: reduce)');
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const num = (v, d = 0, least = d) => v.toLocaleString('en-US', { minimumFractionDigits: least, maximumFractionDigits: d });
const SVG = 'http://www.w3.org/2000/svg';
function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(SVG, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.append(e);
  return e;
}
const html = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

// ---------------------------------------------------------------------------------------------- the chip, in a worker

const bytes = id => Uint8Array.from(atob($(id).textContent), c => c.charCodeAt(0));
async function unzip(id) {
  return new Uint8Array(await new Response(new Blob([bytes(id)]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer());
}
const chip = {
  n: 0, wait: new Map(),
  start() {
    const text = $('x-engine').textContent + $('x-worker').textContent;
    const got = m => { const w = this.wait.get(m.n); this.wait.delete(m.n); m.error ? w.no(new Error(m.error)) : w.yes(m.r); };
    try {
      const worker = new Worker(URL.createObjectURL(new Blob([text], { type: 'text/javascript' })));
      worker.onmessage = e => got(e.data);
      this.post = m => worker.postMessage(m);
    } catch {  // no workers here: run the chip on the page's own thread
      const handle = new Function(text + '\nreturn handle;')();
      this.post = m => setTimeout(() => handle(m, got));
    }
  },
  ask(f, a) { return new Promise((yes, no) => { const n = ++this.n; this.wait.set(n, { yes, no }); this.post({ n, f, a }); }); },
};
// While one question is out, keep only the newest of the ones that follow (a drag asks faster than it can be answered).
function latest(ask, use) {
  let busy = false, next = null;
  const go = async a => {
    busy = true;
    try { use(await ask(a), a); } catch (e) { broken(e); }
    busy = false;
    if (next) { const b = next; next = null; go(b); }
  };
  return a => busy ? next = a : go(a);
}
function broken(e) {
  console.error(e);
  $('fail').hidden = false;
  $('fail').textContent = 'The simulated chip stopped: ' + e.message + '. Reload the page to start it again.';
}
const seen = (node, run, margin = '0px') => new IntersectionObserver((es, o) => { if (es.some(e => e.isIntersecting)) { o.disconnect(); run(); } }, { rootMargin: margin }).observe(node);

// a small referee's card: colour, and a sign for those who cannot see it
const SIGN = ['M5.2 7.4c0-3.3 4.9-3.2 4.9-.3 0 2-2.5 2.1-2.5 4.2M7.6 14v1.6', 'M3.8 10.6l2.8 3 4.8-6.6', 'M4.2 6.6l6.6 7M10.8 6.6l-6.6 7'];
function card(v) {
  const sign = SIGN[v];
  return `<span class="card" style="background:${COLOR[v]}"><svg viewBox="0 0 15 20"><path d="${sign}" fill="none" stroke="${INK}" stroke-width="1.9"/></svg></span>`;
}

// ---------------------------------------------------------------------------------------------------- 1. the call

const call = {
  w: 247, i: 0, v: 0, zones: [], samples: 15,
  get limit() { return this.data.limits[this.i].ns; },
  start(data) {
    this.data = data;
    this.i = data.first;
    const m = /pulse=([\d.]+),(\d+)/.exec(location.hash);
    const target = m ? clamp(+m[1], 105, 560) : 247;
    if (m) this.i = clamp(data.limits.findIndex(l => l.ns >= +m[2]), 0, data.limits.length - 1);
    this.judge = latest(a => chip.ask('pulse', a), (r, a) => this.answer(r, a));
    this.paint = latest(a => chip.ask('zones', a), z => { this.zones = z.map(([w, v]) => [w * NS, v]); this.draw(); });
    this.build();
    addEventListener('resize', () => { this.fitWord(); this.draw(); });
    this.zone();
    if (calm.matches || m) this.set(target); else this.enter(target);
  },
  zone() { this.paint({ limit: this.i, from: 6, to: 36, step: 0.25 }); },
  enter(target) {  // the one entrance: the pulse grows until nobody can tell
    const t0 = performance.now(), from = 118, over = 372;
    const step = now => {
      if (this.touched) return;
      const t = (now - t0) / 1000;
      const ease = x => x < 0 ? 0 : x > 1 ? 1 : x * x * (3 - 2 * x);
      this.set(from + (over - from) * ease((t - .5) / 1.5) - (over - target) * ease((t - 2.4) / 1.1), true);
      if (t < 3.6) requestAnimationFrame(step); else this.set(target);
    };
    requestAnimationFrame(step);
  },
  set(w, quiet) {
    this.w = clamp(w, 105, this.max || 560);
    this.draw();
    this.judge({ limit: this.i, rise: 0.25, fall: 0.25 + this.w / NS, w: this.w, quiet });
  },
  setLimit(ns) {
    const i = clamp(Math.round((ns - this.data.limits[0].ns) / 5), 14, 80);
    if (i === this.i) return;
    this.i = i;
    this.draw(); this.zone();
    this.judge({ limit: i, rise: 0.25, fall: 0.25 + this.w / NS, w: this.w });
  },
  answer(r, a) {
    const lim = this.data.limits[a.limit].ns, w = a.w, v = r.verdict;
    if (v !== this.v || !this.told) {
      this.v = v;
      $('call').dataset.verdict = v;
      document.querySelector('meta[name=theme-color]').content = COLOR[v];
      this.fitWord();
    }
    this.told = true;
    const d = w - lim, off = Math.abs(d), by = off < 0.05 ? 'exactly' : num(off, off < 10 ? 1 : 0, 0);
    const truth = `${num(w, off < 10 ? 1 : 0, 0)} ns. ` + (d < 0 ? `Too short by ${by}.` : off < 0.05 ? 'Just long enough.' : `Long enough by ${by}.`);
    const yes = r.samples * NS >= lim - 1e-6, right = yes === (d >= 0);
    $('says').textContent = ['Too close to call.', 'Long enough, for certain.', 'Too short, for certain.'][v];
    $('other').textContent = yes ? (right ? 'Yes. It is right.' : 'Yes. It is wrong.') : (right ? 'No. It is right.' : 'No. It is wrong.');
    $('truth').textContent = truth;
    $('rule').textContent = lim;
    if (!a.quiet && this.touched) { clearTimeout(this.later); this.later = setTimeout(() => history.replaceState(null, '', `#pulse=${num(w, 1)},${lim}`), 400); }
  },
  fitWord() {
    // Every word fills the same width: the shorter ones are set wider, not bigger. A phone gets one word a line.
    const p = $('word'), tall = innerWidth < 760, room = p.clientWidth;
    p.replaceChildren(...(tall ? WORD[this.v].split(' ') : [WORD[this.v]]).map(t => html('span', { textContent: t })));
    for (const s of p.children) {
      let lo = 62, hi = 125;
      for (let k = 0; k < 7; k++) { const mid = (lo + hi) / 2; s.style.fontStretch = mid + '%'; s.offsetWidth > room ? hi = mid : lo = mid; }
      s.style.fontStretch = lo + '%';
      if (s.offsetWidth > room) s.style.transform = `scaleX(${room / s.offsetWidth})`;
    }
  },
  x(t) { return this.x0 + t * this.k; },
  build() {
    const svg = $('wire');
    this.g = {};
    for (const k of ['ticks', 'zones', 'rule', 'wave', 'size', 'end']) this.g[k] = el('g', {}, svg);
    const grab = (g, label, get, set) => {
      Object.entries({ class: 'grab', tabindex: 0, role: 'slider', 'aria-label': label }).forEach(([k, v]) => g.setAttribute(k, v));
      g.addEventListener('pointerdown', e => {
        this.touched = true;
        g.setPointerCapture(e.pointerId);
        const at = e.clientX, was = get();
        const move = q => { set(was + (q.clientX - at) / this.k); q.preventDefault(); };
        const up = () => { g.removeEventListener('pointermove', move); g.removeEventListener('pointerup', up); g.removeEventListener('pointercancel', up); };
        g.addEventListener('pointermove', move); g.addEventListener('pointerup', up); g.addEventListener('pointercancel', up);
        e.preventDefault(); g.focus({ focusVisible: false });
      });
      g.addEventListener('keydown', e => {
        const s = { ArrowLeft: -1, ArrowRight: 1, ArrowDown: -1, ArrowUp: 1, PageDown: -20, PageUp: 20 }[e.key];
        if (s) { this.touched = true; e.preventDefault(); set(get() + s * (g === this.g.rule ? 5 : e.shiftKey ? 10 : 1)); }
      });
    };
    grab(this.g.end, 'End of the pulse, nanoseconds', () => this.w, w => this.set(w));
    grab(this.g.rule, 'Shortest allowed pulse, nanoseconds', () => this.limit, w => this.setLimit(w));
  },
  draw() {
    const svg = $('wire'), W = svg.clientWidth, H = svg.clientHeight, g = this.g, small = W < 700;
    if (!W) return;
    const span = small ? 430 : 620, lead = small ? 24 : 70;
    this.k = W / (span + lead); this.x0 = lead * this.k; this.max = span - (small ? 36 : 45);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    for (const k in g) g[k].replaceChildren();
    const zh = small ? 30 : 38, floor = H - zh - 24, hi = 58, xr = this.x(0), xf = this.x(this.w), xl = this.x(this.limit);
    // clock ticks, the chip's looks
    let d = '';
    for (let t = -0.25 * NS - Math.ceil(lead / NS) * NS; t < span; t += NS) if (this.x(t) >= 0) d += `M${this.x(t).toFixed(1)} ${H - zh - 7}v7`;
    el('path', { d, stroke: INK, 'stroke-width': 1, opacity: .45 }, g.ticks);
    // where a pulse that ends here gets which answer
    const z = this.zones;
    for (let a = 0; a < z.length;) {
      let b = a;
      while (b < z.length && z[b][1] === z[a][1]) b++;
      const xa = a ? this.x(z[a][0]) : this.x(100), xb = b < z.length ? this.x(z[b][0]) : W;
      el('rect', { x: xa, y: H - zh, width: Math.max(0, xb - xa), height: zh, fill: COLOR[z[a][1]] }, g.zones);
      if (xb - xa > 74) el('text', { x: xa + 10, y: H - zh / 2 + 5, 'font-size': small ? 13 : 15, 'font-weight': 640, fill: INK }, g.zones).textContent = WORD[z[a][1]];
      a = b;
    }
    // the rule
    el('path', { d: `M${xl} 34V${H - zh}`, stroke: INK, 'stroke-width': 1.5, 'stroke-dasharray': '5 5' }, g.rule);
    const tag = el('g', {}, g.rule), label = el('text', { x: xl, y: 24, 'text-anchor': 'middle', 'font-size': small ? 14 : 15, 'font-weight': 600, fill: INK }, tag);
    label.textContent = `at least ${this.limit} ns`;
    const lw = small ? 118 : 128;
    tag.insertBefore(el('rect', { class: 'ring', x: xl - lw / 2, y: 5, width: lw, height: 29, fill: '#fff', stroke: INK, 'stroke-width': 1.5 }), label);
    el('rect', { x: xl - lw / 2 - 6, y: 0, width: lw + 12, height: 44, fill: 'transparent' }, g.rule);
    // the wire
    el('path', { d: `M-5 ${floor}H${xr}V${hi}H${xf}V${floor}H${W + 5}`, fill: 'none', stroke: INK, 'stroke-width': small ? 5 : 7, 'stroke-linejoin': 'miter' }, g.wave);
    // how long it is
    const mid = (xr + xf) / 2, ny = hi + (floor - hi) * .56;
    el('text', { x: mid, y: ny, 'text-anchor': 'middle', 'font-size': small ? 34 : 52, 'font-weight': 700, 'letter-spacing': '-.01em', fill: INK }, g.size).textContent = `${num(this.w)} ns`;
    // its end, to be pulled
    const cy = (hi + floor) / 2;
    el('path', { d: `M${xf} ${floor}V${H - zh}`, stroke: INK, 'stroke-width': 1.5 }, g.end);
    el('path', { d: `M${xf - 7} ${H - zh - 9}h14l-7 9z`, fill: INK }, g.end);
    el('rect', { x: xf - 26, y: hi - 10, width: 52, height: floor - hi + 40, fill: 'transparent' }, g.end);
    el('circle', { class: 'ring', cx: xf, cy, r: 21, fill: INK, stroke: '#fff', 'stroke-width': 3 }, g.end);
    el('path', { d: `M${xf - 5} ${cy - 6}l-6 6 6 6M${xf + 5} ${cy - 6}l6 6-6 6`, fill: 'none', stroke: '#fff', 'stroke-width': 2.4 }, g.end);
    const aria = (n, v, a, b) => { n.setAttribute('aria-valuenow', Math.round(v)); n.setAttribute('aria-valuemin', a); n.setAttribute('aria-valuemax', b); n.setAttribute('aria-valuetext', `${Math.round(v)} nanoseconds`); };
    aria(g.end, this.w, 105, Math.round(this.max)); aria(g.rule, this.limit, 170, 500);
  },
};

// ---------------------------------------------------------------------------------- 2. two pulses, the same samples

const twins = {
  p: [[0.75, 15.25], [0.25, 15.75]], v: [null, null],  // rise and fall, in ticks after tick 0
  start() {
    this.judge = latest(async a => [await chip.ask('pulse', { limit: call.data.first, rise: a[0][0], fall: a[0][1] }), await chip.ask('pulse', { limit: call.data.first, rise: a[1][0], fall: a[1][1] })],
      r => { this.v = r.map(q => q.verdict); this.draw(); });
    addEventListener('resize', () => this.draw());
    this.build(); this.draw(); this.judge(this.p.map(q => q.slice()));
  },
  build() {
    const svg = $('twins');
    this.back = el('g', {}, svg); this.hands = [];
    for (const k of [0, 1]) for (const e of [0, 1]) {
      const g = el('g', { class: 'grab', tabindex: 0, role: 'slider', 'aria-label': `${e ? 'End' : 'Start'} of pulse ${'AB'[k]}` }, svg);
      this.hands.push(g);
      const set = v => {
        this.p[k][e] = e ? clamp(v, this.p[k][0] + 7, this.n - .5) : clamp(v, -.9, this.p[k][1] - 7);
        this.draw(); this.judge(this.p.map(q => q.slice()));
      };
      g.addEventListener('pointerdown', ev => {
        g.setPointerCapture(ev.pointerId);
        const at = ev.clientX, was = this.p[k][e], move = q => set(was + (q.clientX - at) / this.k);
        const up = () => { g.removeEventListener('pointermove', move); g.removeEventListener('pointerup', up); g.removeEventListener('pointercancel', up); };
        g.addEventListener('pointermove', move); g.addEventListener('pointerup', up); g.addEventListener('pointercancel', up);
        ev.preventDefault();
      });
      g.addEventListener('keydown', ev => { const s = { ArrowLeft: -1, ArrowRight: 1 }[ev.key]; if (s) { ev.preventDefault(); set(this.p[k][e] + s / 16); } });
    }
  },
  draw() {
    const svg = $('twins'), W = svg.clientWidth, H = svg.clientHeight, small = W < 760, b = this.back;
    if (!W) return;
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    b.replaceChildren();
    const left = small ? 14 : Math.max(18, W * .044), right = small ? 14 : 300;
    this.n = 17.6;
    this.k = (W - left - right) / (this.n + 1.2);
    const x = t => left + (t + 1.2) * this.k, rows = small ? [72, 208] : [62, 212], h = small ? 62 : 84;
    const looks = this.p.map(([r, f]) => Array.from({ length: 19 }, (_, t) => t - 1).map(t => r < t && t <= f));
    let same = true;
    looks[0].forEach((v, i) => { if (v !== looks[1][i]) same = false; });
    let d = '';
    for (let t = -1; t <= 17; t++) d += `M${x(t)} ${rows[0] - 22}V${rows[1] + h + 12}`;
    el('path', { d, stroke: INK, 'stroke-width': 1, opacity: .22 }, b);
    el('text', { x: x(-1), y: H - 12, 'font-size': 14.5, fill: SOFT }, b).textContent = small ? 'Each line: the chip looks' : 'Each line is one look, 16.7 ns apart';
    this.p.forEach(([r, f], k) => {
      const y = rows[k], lo = y + h, ns = (f - r) * NS, ok = ns >= 250 - 1e-9;
      el('path', { d: `M${x(-1.2)} ${lo}H${x(r)}V${y}H${x(f)}V${lo}H${x(this.n)}`, fill: 'none', stroke: INK, 'stroke-width': small ? 4 : 5.5 }, b);
      looks[k].forEach((v, i) => el('circle', { cx: x(i - 1), cy: v ? y : lo, r: small ? 4.2 : 7, fill: v ? INK : '#fff', stroke: INK, 'stroke-width': small ? 1.8 : 2.5 }, b));
      const n = looks[k].filter(Boolean).length, tx = small ? left : W - right + 26, ty = small ? y - 32 : y + 14;
      const t1 = el('text', { x: tx, y: ty, 'font-size': small ? 16 : 21, 'font-weight': 660, fill: INK }, b);
      t1.textContent = `${'AB'[k]}: ${num(ns, 1)} ns, ${ok ? 'long enough' : 'too short'}`;
      if (!small) el('text', { x: tx, y: ty + 25, 'font-size': 16, fill: INK }, b).textContent = `High at ${n} looks`;
      if (this.v[k] !== null) {
        const c = this.v[k], cx = small ? W - 14 - 118 : tx, cy = small ? ty - 16 : ty + 40;
        const k2 = small ? 1.05 : 1.45, cg = el('g', { transform: `translate(${cx} ${cy}) scale(${k2})` }, b);
        el('rect', { width: 15, height: 20, rx: 2.6, fill: COLOR[c] }, cg);
        el('path', { d: SIGN[c], fill: 'none', stroke: INK, 'stroke-width': 1.9 }, cg);
        el('text', { x: cx + (small ? 22 : 31), y: cy + (small ? 16 : 21), 'font-size': small ? 15 : 18, 'font-weight': 640, fill: INK }, b).textContent = WORD[c];
      }
      this.p[k].forEach((t, e) => {
        const g = this.hands[2 * k + e], cy = y + h / 2;
        g.replaceChildren();
        el('rect', { x: x(t) - 22, y: y - 8, width: 44, height: h + 16, fill: 'transparent' }, g);
        el('circle', { class: 'ring', cx: x(t), cy, r: small ? 10 : 12, fill: '#fff', stroke: INK, 'stroke-width': 2.5 }, g);
        el('path', { d: `M${x(t) - 2.5} ${cy - 3.5}l-3.5 3.5 3.5 3.5M${x(t) + 2.5} ${cy - 3.5}l3.5 3.5-3.5 3.5`, fill: 'none', stroke: INK, 'stroke-width': 1.8 }, g);
        g.setAttribute('aria-valuenow', num(t * NS, 1)); g.setAttribute('aria-valuetext', `${num(t * NS, 1)} nanoseconds after the first look`);
      });
    });
    const ok = this.p.map(([r, f]) => (f - r) * NS >= 250 - 1e-9);
    $('twinsay').textContent = !same ? 'Now one look differs, so the chip has something to go on. Drag the ends until all the dots agree again.'
      : ok[0] !== ok[1] ? 'Every look is the same, and only one pulse is long enough. Whoever must answer yes or no is wrong about one of them. Referee has a third answer.'
      : 'Every look is the same. Drag an end: until a dot changes, no checker with this clock can notice.';
  },
};

// ------------------------------------------------------------------------------------------- 3. a thousand calls

const race = {
  lo: 130, hi: 480, bins: 35, n: 0, clocks: 0,
  start() {
    this.b = Array.from({ length: this.bins }, () => ({ r: [0, 0, 0], ok: [0, 0], no: 0 }));
    this.wrong = [0, 0]; this.cant = 0; this.shown = 1;
    addEventListener('resize', () => this.draw());
    $('more').onclick = () => this.run(1000);
    $('lots').onclick = () => this.run(10000);
    this.draw(); this.say();
    seen($('race'), () => this.n || this.run(1000), '-15% 0px');
  },
  async run(count) {
    if (this.busy) return;
    this.busy = true; $('more').disabled = $('lots').disabled = true;
    const w = [], p = [], first = this.n === 0;
    for (let k = 0; k < count; k++) { w.push((this.lo + Math.random() * (this.hi - this.lo)) / NS); p.push(Math.random()); }
    try {
      const r = await chip.ask('many', { limit: call.data.first, widths: w, phases: p, period: 48 });
      this.clocks += r.cycles;
      const add = (from, to) => {
        for (let k = from; k < to; k++) {
          const ns = w[k] * NS, b = this.b[Math.min(this.bins - 1, Math.floor((ns - this.lo) / (this.hi - this.lo) * this.bins))], ok = ns >= 250, v = r.verdicts[k];
          b.r[v]++; this.n++;
          if (!v) this.cant++;
          if (v && (v === 1) !== ok) this.wrong[0]++;
          const yes = r.counts[k] * NS >= 250 - 1e-6;
          if (yes === ok) b.ok[yes ? 1 : 0]++; else { b.no++; this.wrong[1]++; }
        }
      };
      if (calm.matches) { add(0, count); this.draw(); this.say(); }
      else await new Promise(done => {
        const t0 = performance.now(), T = first ? 2600 : 1300;
        let at = 0;
        const step = now => {
          const to = Math.min(count, Math.round(count * Math.min(1, (now - t0) / T)));
          add(at, to); at = to; this.draw(); this.say();
          at < count ? requestAnimationFrame(step) : done();
        };
        requestAnimationFrame(step);
      });
    } catch (e) { broken(e); }
    this.busy = false; $('more').disabled = $('lots').disabled = false;
  },
  say() {
    $('tallychip').innerHTML = `<b>${num(this.wrong[0])}</b><strong>wrong from the Referee.</strong> ${this.n ? `It said can’t tell ${num(this.cant)} times.` : ''}`;
    $('tallyother').innerHTML = `<b>${num(this.wrong[1])}</b><strong>wrong from the yes-or-no checker.</strong> All of them just below the limit, all of them “yes”.`;
    if (!this.wrong[1]) $('tallyother').innerHTML = '<b>0</b><strong>wrong from the yes-or-no checker,</strong> so far.';
    $('total').textContent = this.n ? `${num(this.n)} pulses, ${num(this.clocks)} chip clocks simulated here` : '';
  },
  draw() {
    const c = $('race'), W = c.clientWidth, H = c.clientHeight;
    if (!W) return;
    const g = context(c), small = W < 560, gap = small ? 1 : 2, half = (H - 58) / 2, x = ns => (ns - this.lo) / (this.hi - this.lo) * W, bw = W / this.bins;
    const top = Math.max(30, ...this.b.map(b => b.r[0] + b.r[1] + b.r[2])) * 1.04, u = (half - 26) / top;
    const stack = (b, base, parts) => {
      let y = base;
      for (const [n, col] of parts) if (n) {
        g.fillStyle = col;
        const h = n * u;
        if (u >= 3.4) for (let k = 0; k < n; k++) g.fillRect(this.x0 + gap / 2, y - (k + 1) * u + .8, bw - gap, u - .8); else g.fillRect(this.x0 + gap / 2, y - h, bw - gap, h);
        y -= h;
      }
    };
    const y1 = half, y2 = 2 * half + 26;
    this.b.forEach((b, i) => {
      this.x0 = i * bw;
      stack(b, y1, [[b.r[2], COLOR[2]], [b.r[0], COLOR[0]], [b.r[1], COLOR[1]]]);
      stack(b, y2, [[b.ok[0], COLOR[2]], [b.ok[1], COLOR[1]], [b.no, INK]]);
    });
    g.strokeStyle = INK; g.lineWidth = 1.5;
    for (const y of [y1, y2]) { g.beginPath(); g.moveTo(0, y + .75); g.lineTo(W, y + .75); g.stroke(); }
    g.setLineDash([5, 5]); g.beginPath(); g.moveTo(x(250), 0); g.lineTo(x(250), y2); g.stroke(); g.setLineDash([]);
    g.fillStyle = INK; g.font = '640 16px Archivo';
    g.fillText('Referee', 0, 14); g.fillText('Yes-or-no checker', 0, y1 + 28);
    g.font = '500 14px Archivo'; g.textAlign = 'center';
    for (const ns of small ? [150, 250, 350, 450] : [150, 200, 250, 300, 350, 400, 450]) g.fillText(ns === 250 ? '250 ns, the rule' : String(ns), x(ns), y2 + 22);
    g.textAlign = 'left';
  },
};

function context(c) {  // a canvas in CSS pixels, cleared
  const r = Math.min(3, devicePixelRatio || 1), W = c.clientWidth, H = c.clientHeight;
  if (c.width !== Math.round(W * r) || c.height !== Math.round(H * r)) { c.width = Math.round(W * r); c.height = Math.round(H * r); }
  const g = c.getContext('2d');
  g.setTransform(r, 0, 0, r, 0, 0); g.clearRect(0, 0, W, H);
  g.textAlign = 'left'; g.textBaseline = 'alphabetic';
  return g;
}

// ------------------------------------------------------------------------------------------------- 4. the stage

const stage = {
  patches: [], custom: null, sel: null, head: 0, a: 0, z: 1, playing: false,
  start(list) {
    this.list = list;
    const box = $('list');
    list.forEach((s, i) => {
      const t = s.thumb, up = 2, dn = 12;
      let lv = t[0], d = `M0 ${lv ? up : dn}`;
      for (const x of t.slice(1)) { lv = 1 - lv; d += `H${x}V${lv ? up : dn}`; }
      const b = html('button', { className: 'item', id: 'p-' + s.id, tabIndex: -1 });
      b.setAttribute('role', 'option');
      b.innerHTML = `<span>${s.name}</span><small>${s.rate}</small><svg viewBox="0 0 1000 14" preserveAspectRatio="none" aria-hidden="true"><path d="${d}H1000"/></svg>`;
      b.onclick = () => this.pick(s.id);
      box.append(b);
    });
    box.addEventListener('keydown', e => {
      const s = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
      if (s) { e.preventDefault(); const i = list.findIndex(q => q.id === this.id); this.pick(list[(i + s + list.length) % list.length].id); }
    });
    const c = $('scope');
    c.addEventListener('pointerdown', e => this.down(e));
    c.addEventListener('pointermove', e => { if (!this.drag) this.hover(e); });
    c.addEventListener('pointerleave', () => { this.hot = null; if (!this.drag) this.draw(); });
    c.addEventListener('wheel', e => {
      if (e.ctrlKey || e.metaKey) { e.preventDefault(); this.zoom(Math.exp(e.deltaY * .004), this.t(e.offsetX)); }
      else if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) { e.preventDefault(); this.pan(e.deltaX * (this.z - this.a) / (this.W - this.gut)); }
    }, { passive: false });
    c.addEventListener('keydown', e => {
      const w = this.z - this.a, k = { ArrowLeft: () => this.seek(this.head - w / 40), ArrowRight: () => this.seek(this.head + w / 40), '+': () => this.zoom(.7), '=': () => this.zoom(.7), '-': () => this.zoom(1.4) }[e.key];
      if (k) { e.preventDefault(); k(); }
    });
    const m = $('map');
    m.addEventListener('pointerdown', e => {
      m.setPointerCapture(e.pointerId);
      const go = q => { const w = this.z - this.a, t = q.offsetX / m.clientWidth * this.r.n; this.view(t - w / 2, t + w / 2); };
      go(e); m.onpointermove = go; m.onpointerup = m.onpointercancel = () => { m.onpointermove = null; };
    });
    $('run').onclick = () => this.playing ? this.stop() : this.go();
    $('in').onclick = () => this.zoom(.6); $('out').onclick = () => this.zoom(1 / .6);
    $('fit').onclick = () => this.view(0, this.r.n);
    $('next').onclick = () => this.step(1); $('prev').onclick = () => this.step(-1);
    $('early').onclick = () => this.nudge(-1); $('late').onclick = () => this.nudge(1);
    $('break').onclick = () => this.spoil();
    $('undo').onclick = () => { this.patches = []; this.sel = null; this.again(true); };
    addEventListener('resize', () => this.draw());
    this.ask = latest(a => chip.ask('play', { id: a.id, options: { actions: a.actions, patches: a.patches, flops: a.flops } }), (r, a) => this.got(r, a));
    const h = location.hash.slice(1);
    this.pick(list.some(s => s.id === h) ? h : 'uart', true);
    if (list.some(s => s.id === h)) $('speak').scrollIntoView();
  },
  pick(id, first) {
    const s = this.s = this.list.find(q => q.id === id);
    if (this.id) $('p-' + this.id).setAttribute('aria-selected', 'false');
    this.id = id;
    const item = $('p-' + id), box = $('list');
    item.setAttribute('aria-selected', 'true'); box.setAttribute('aria-activedescendant', 'p-' + id);
    if (item.offsetTop < box.scrollTop || item.offsetTop + item.offsetHeight > box.scrollTop + box.clientHeight) box.scrollTop = item.offsetTop - 60;
    if (box.scrollWidth > box.clientWidth) box.scrollLeft = item.offsetLeft - 20;
    $('pname').textContent = s.name; $('pwhat').textContent = `${s.what}. ${s.rate}.`.replace('..', '.');
    this.patches = []; this.custom = null; this.sel = null; this.fresh = true;
    this.rules = s.rules.filter(q => q.judged);
    this.nets = s.nets.filter(n => !s.hide.includes(n.name));
    this.form();
    for (const [e, pre, file] of [[1, 'pcode', 'pfile'], [0, 'rcode', 'rfile']]) {
      $(pre).replaceChildren(...s.text[e].map(t => html('div', { textContent: t || ' ' })));
      $(pre).scrollTop = 0;
      $(file).textContent = e ? s.program : `made from ${s.contract}`;
    }
    this.lit = [-1, -1];
    $('scope').style.height = this.height() + 'px';
    this.again(true);
    if (!first) history.replaceState(null, '', '#' + id);
  },
  get tall() { const n = this.nets.length; return n > 4 ? 44 : n > 2 ? 58 : n === 2 ? 72 : 118; },
  height() { return 34 + this.nets.length * this.tall + 20 + this.rules.length * 25 + 14; },
  again(flops) { this.ask({ id: this.id, actions: this.custom, patches: this.patches.map(p => p.wire), flops }); },
  got(r, a) {
    if (a.id !== this.id) return;
    this.r = r;
    this.edges = {};
    for (const n of this.nets) {
      const out = [], b = 8 + n.bit;
      for (let t = 1; t < r.n; t++) if ((r.pins[t] ^ r.pins[t - 1]) >> b & 1) out.push(t);
      this.edges[n.name] = out;
    }
    const slot = Object.fromEntries(this.rules.map((q, i) => [q.slot, i]));
    r.judged.forEach(j => { j.row = slot[j.slot]; });
    r.judged = r.judged.filter(j => j.row !== undefined);
    this.text = this.decode();
    const read = this.text.map(q => q[2]).join(' ');
    if (!a.patches.length) this.clean = read;
    this.fooled = a.patches.length && read ? (read === this.clean ? 'same' : 'other') : '';
    if (this.fresh) {
      this.fresh = false;
      const busy = this.nets.map(n => this.edges[n.name]).sort((p, q) => q.length - p.length)[0], few = this.W && this.W < 560 ? 11 : 24;
      // open on the first stretch where the bus is busy, not on a wait for the host
      const n = Math.min(few, busy.length - 1), span = i => busy[i + n] - busy[i], least = Math.min(...busy.slice(0, busy.length - n).map((_, i) => span(i)));
      const i0 = busy.findIndex((_, i) => i + n < busy.length && span(i) <= least * 1.3), a0 = busy[Math.max(0, i0)], z0 = busy[Math.max(0, i0) + n], pad = (z0 - a0) * .05;
      this.view(a0 - pad * 1.6, z0 + pad);
      this.head = calm.matches ? this.z : this.a;
      if (!calm.matches && this.visible) this.go(); else if (!calm.matches) { this.head = this.z; seen($('scope'), () => { this.visible = true; this.head = this.a; this.go(); }, '-20% 0px'); }
    }
    $('undo').hidden = !this.patches.length; $('break').hidden = !$('undo').hidden;
    if (a.flops) die.run(this);
    this.talk(); this.draw();
  },

  // ---- what the visitor can say
  form() {
    const f = $('say'), s = this.s, text = (label, value, max, use) => {
      const i = html('input', { type: 'text', value, maxLength: max, spellcheck: false, id: 'says-in' });
      i.oninput = () => { const v = use(i.value); if (v) { this.custom = v; this.fresh = true; this.patches = []; this.again(true); } };
      f.append(html('label', { htmlFor: 'says-in', textContent: label }), i);
    };
    f.replaceChildren(); f.onsubmit = e => e.preventDefault();
    const go = [['run', 1], ['wait', 1040], ['run', 0], ['wait', 640], ['trace'], ['wait', 300]];
    const hex = (v, most) => { const b = (v.match(/[0-9a-f]{1,2}/gi) || []).map(x => parseInt(x, 16)).slice(0, most); return b.length ? b : null; };
    if (s.id === 'uart') text('Type something', 'Hi!', 12, v => {
      const b = [...v].map(c => c.charCodeAt(0)).filter(c => c < 256);
      return b.length ? [...go, ...b.map(x => ['push', x]), ['wait', Math.min(b.length, 5) * 5210 + 1200], ['end']] : null;
    });
    else if (s.id === 'spi') text('Bytes to send', '9F 35 C2', 17, v => {
      const b = hex(v, 6);
      return b && [...go, ...b.flatMap(x => [['push', 0], ['push', x], ['pop']]), ['push', 255], ['wait', 1500], ['end']];
    });
    else if (s.id === 'i2c') text('Bytes for the EEPROM', '10 3C', 11, v => {
      const b = hex(v, 4);
      return b && [...go, ['push', 0x53], ...[0xa0, ...b].flatMap(x => [['push', 0x58], ['push', x], ['pop'], ['push', 0x41], ['pop']]), ['push', 0x50], ['pop'], ['wait', 400], ['end']];
    });
    else if (s.id === 'ws2812') {
      const ins = ['#ff3010', '#00a0ff'].map((v, k) => html('input', { type: 'color', value: v, ariaLabel: `Colour of LED ${k + 1}` }));
      this.leds = [0, 1].map(() => html('span', { className: 'led' }));
      const send = () => {
        const b = ins.flatMap(i => { const [r, g, bl] = [1, 3, 5].map(k => parseInt(i.value.slice(k, k + 2), 16)); return [g, r, bl]; });
        this.custom = [...go, ['push', 2], ...b.map(x => ['push', x]), ['pop'], ['wait', 300], ['end']];
      };
      ins.forEach(i => { i.oninput = () => { send(); this.patches = []; this.again(true); }; });
      send();
      f.append(html('label', { textContent: 'Send two colours' }), ...ins, html('label', { textContent: 'The LEDs read' }), ...this.leds);
    } else f.append(html('span', { className: 'note', textContent: s.sent }));
  },
  // What an ordinary decoder reads off the wires: the content, never the timing. -> [[from, to, text], ...]
  decode() {
    const d = this.s.decode, r = this.r, out = [];
    if (!d) return out;
    const bit = name => 8 + this.s.nets.find(n => n.name === name).bit, at = (b, t) => r.pins[Math.min(t, r.n - 1)] >> b & 1, hx = v => v.toString(16).toUpperCase().padStart(2, '0');
    if (d.kind === 'uart') {
      const b = bit(d.net);
      for (let t = 1; t < r.n - 9 * d.bit; t++) if (at(b, t - 1) && !at(b, t)) {
        let v = 0;
        for (let k = 0; k < 8; k++) v |= at(b, Math.round(t + (1.5 + k) * d.bit)) << k;
        out.push([t, t + 10 * d.bit, d.ascii && v > 31 && v < 127 ? `“${String.fromCharCode(v)}”  ${hx(v)}` : hx(v)]);
        t += Math.round(9.5 * d.bit);
      }
    } else if (d.kind === 'spi' || d.kind === 'i2c') {
      const c = bit(d.sck || d.scl), a = bit(d.data || d.sda), i2c = d.kind === 'i2c';
      let bits = [], since = 0, first = true;
      for (let t = 1; t < r.n; t++) {
        const c0 = at(c, t - 1), c1 = at(c, t);
        if (i2c && c0 && c1 && at(a, t - 1) !== at(a, t)) { out.push([t, t, at(a, t) ? 'STOP' : 'START']); bits = []; first = !at(a, t); }
        else if (!c0 && c1) {
          if (!bits.length) since = t;
          bits.push(at(a, t));
          if (bits.length === 8) { const v = parseInt(bits.join(''), 2); out.push([since, t, i2c && first ? `address ${hx(v >> 1)}, ${v & 1 ? 'read' : 'write'}` : hx(v)]); if (!i2c) bits = []; first = false; }
          if (bits.length === 9) { out.push([t, t, bits[8] ? 'no ack' : 'ack']); bits = []; }
        }
      }
    } else if (d.kind === 'pulse') {
      const b = bit(d.net), v = [];
      let up = 0, acc = [], since = 0;
      for (let t = 1; t < r.n; t++) {
        if (!at(b, t - 1) && at(b, t)) { up = t; if (!acc.length) since = t; }
        else if (at(b, t - 1) && !at(b, t)) { acc.push(+(t - up > d.split)); if (acc.length === 8) { const x = parseInt(acc.join(''), 2); v.push(x); out.push([since, t, `${['green', 'red', 'blue'][(v.length - 1) % 3]} ${hx(x)}`]); acc = []; } }
      }
      if (this.leds) this.leds.forEach((l, k) => { const [g, r2, bl] = v.slice(3 * k, 3 * k + 3); l.style.background = bl === undefined ? '#000' : `rgb(${r2} ${g} ${bl})`; });
    }
    return out;
  },

  // ---- moving about
  t(x) { return this.a + (x - this.gut) / (this.W - this.gut) * (this.z - this.a); },
  x(t) { return this.gut + (t - this.a) / (this.z - this.a) * (this.W - this.gut); },
  view(a, z) {
    const w = clamp(z - a, 60, this.r.n);
    this.a = clamp(a, 0, this.r.n - w); this.z = this.a + w;
    this.draw();
  },
  zoom(f, at = this.sel ? this.sel.t : clamp(this.head, this.a, this.z)) { this.view(at - (at - this.a) * f, at + (this.z - at) * f); },
  pan(d) { this.view(this.a + d, this.z + d); },
  seek(t) { this.head = clamp(t, 0, this.r.n - 1); if (this.head < this.a || this.head > this.z) this.pan(this.head - (this.a + this.z) / 2); this.talk(); this.draw(); },
  go() {
    if (this.head >= this.r.n - 2 || (this.head >= this.z - 1 && this.z < this.r.n)) this.head = this.head >= this.r.n - 2 ? 0 : this.head;
    if (this.head < this.a || this.head > this.z) this.view(this.head, this.head + this.z - this.a);
    this.playing = true; this.last = 0;
    $('run').textContent = 'Pause'; $('run').setAttribute('aria-pressed', 'true');
    const step = now => {
      if (!this.playing) return;
      if (this.last) {
        this.head += (now - this.last) / 7000 * (this.z - this.a);
        if (this.head > this.a + (this.z - this.a) * .86 && this.z < this.r.n) { const d = this.head - this.a - (this.z - this.a) * .86; this.a += d; this.z += d; if (this.z > this.r.n) { this.a -= this.z - this.r.n; this.z = this.r.n; } }
        if (this.head >= this.r.n - 1) { this.head = this.r.n - 1; this.stop(); }
      }
      this.last = now; this.talk(true); this.draw();
      if (this.playing) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  },
  stop() { this.playing = false; $('run').textContent = 'Play'; $('run').setAttribute('aria-pressed', 'false'); this.talk(); },

  // ---- pulling an edge out of place
  near(x, y) {
    let best = null;
    this.nets.forEach((n, i) => {
      const [top, bot] = this.lane(i);
      if (n.ch < 0 || y < top - 8 || y > bot + 8) return;
      const es = this.edges[n.name];
      es.forEach((t, k) => { const d = Math.abs(this.x(t) - x); if (d < 14 && (!best || d < best.d)) best = { d, net: n, k, t }; });
    });
    return best;
  },
  hover(e) {
    const h = this.r && this.near(e.offsetX, e.offsetY), j = !h && this.r && this.barAt(e.offsetX, e.offsetY);
    $('scope').style.cursor = h ? 'ew-resize' : j ? 'pointer' : 'crosshair';
    if ((h && h.t) !== (this.hot && this.hot.t)) { this.hot = h; this.draw(); }
  },
  down(e) {
    if (!this.r) return;
    const c = $('scope'), x = e.offsetX, y = e.offsetY, h = this.near(x, y);
    if (e.pointerType === 'mouse' && e.button) return;
    c.setPointerCapture(e.pointerId);
    this.stop(); this.hot = null;
    const sx = e.clientX;
    let moved = false;
    if (h) {
      this.sel = { net: h.net, t: h.t, org: this.origin(h), k: h.k };
      this.drag = q => { if (!moved && Math.abs(q.clientX - sx) < 3) return; moved = true; this.pull(Math.round(this.t(q.clientX - c.getBoundingClientRect().left))); };
    } else {
      const j = this.barAt(x, y);
      if (j) { this.pin = j; this.sel = null; this.head = Math.max(j.x, j.y, j.at); }
      else { this.pin = null; this.seek(this.t(x)); this.drag = q => this.seek(this.t(q.clientX - c.getBoundingClientRect().left)); }
    }
    const move = q => this.drag && this.drag(q);
    const up = () => { c.removeEventListener('pointermove', move); c.removeEventListener('pointerup', up); c.removeEventListener('pointercancel', up); if (h && moved) this.again(true); this.drag = null; this.talk(); this.draw(); };
    c.addEventListener('pointermove', move); c.addEventListener('pointerup', up); c.addEventListener('pointercancel', up);
    this.talk(); this.draw();
  },
  origin(h) {  // where this edge was before anyone touched it
    const p = this.patches.find(q => q.net === h.net.name && q.to === h.t);
    return p ? p.from : h.t;
  },
  pull(to) {
    const s = this.sel, org = s.org, bit = 8 + s.net.bit, es = this.edges[s.net.name], k = es.indexOf(s.t);
    if (k < 0) return;
    const lo = k ? es[k - 1] + 3 : 1, hi = k < es.length - 1 ? es[k + 1] - 3 : this.r.n - 2;
    to = clamp(to, lo, hi);
    if (to === s.t) return;
    const level = this.r.pins[s.t] >> bit & 1;
    this.patches = this.patches.filter(p => !(p.net === s.net.name && p.from === org));
    if (to !== org) this.patches.push({ net: s.net.name, from: org, to, wire: to < org ? [s.net.bit, to, org, level] : [s.net.bit, org, to, 1 - level] });
    // the picture follows the hand at once; the chip's answer follows a moment later
    es[k] = to;
    const lvl = to < s.t ? level : 1 - level;
    for (let t = Math.min(to, s.t); t < Math.max(to, s.t); t++) this.r.pins[t] = lvl ? this.r.pins[t] | 1 << bit : this.r.pins[t] & ~(1 << bit);
    s.t = to;
    this.head = this.z;
    if (this.r.n < 120000 || !this.drag) this.again(!this.drag);
    this.draw();
  },
  step(d) {
    this.stop();
    const all = this.nets.filter(n => n.ch >= 0).flatMap(n => this.edges[n.name].map((t, k) => ({ net: n, t, k }))).sort((p, q) => p.t - q.t);
    const from = this.sel ? this.sel.t : d > 0 ? this.a - 1 : this.z + 1;
    let i = this.sel ? all.findIndex(q => q.t === this.sel.t && q.net === this.sel.net) + d : d > 0 ? all.findIndex(q => q.t > from) : all.findLastIndex(q => q.t < from);
    i = clamp(i, 0, all.length - 1);
    const h = all[i];
    this.sel = { net: h.net, t: h.t, k: h.k, org: this.origin(h) };
    if (h.t < this.a || h.t > this.z) this.pan(h.t - (this.a + this.z) / 2);
    this.head = this.z; this.pin = null; this.talk(); this.draw();
  },
  // Pull one edge until a rule breaks. The candidates near the middle of the view are tried on the chip first.
  async spoil() {
    this.stop(); this.pin = null;
    const w = this.z - this.a, mid = this.a + w * .45, id = this.id, plans = [];
    for (const j of this.r.judged) {
      const q = this.rules[j.row], lim = q.ns / NS, [line] = q.to.split(' '), n = this.nets.find(m => m.line === line);
      if (!q.can || j.x < 0 || j.verdict === 2 || !n || (q.kind === 'min' && j.y - j.x > 2.4 * lim)) continue;
      const es = this.edges[n.name], k = es.indexOf(j.y), to = Math.round(j.x + lim * (q.kind === 'min' ? .55 : 1.3));
      if (k < 1 || to < es[k - 1] + 7 || (k + 1 < es.length && to > es[k + 1] - 7) || (q.kind === 'min' ? to >= j.y : to <= j.y)) continue;
      const level = this.r.pins[j.y] >> 8 + n.bit & 1;
      plans.push({ net: n, k, t: j.y, to, far: Math.abs(j.y - mid) + (q.kind === 'min' ? 0 : w / 3), wire: to < j.y ? [n.bit, to, j.y, level] : [n.bit, j.y, to, 1 - level] });
    }
    plans.sort((p, q) => p.far - q.far);
    let h;
    try {
      for (const p of plans.slice(0, 6)) {
        const r = await chip.ask('play', { id, options: { actions: this.custom, patches: [p.wire] } });
        if (this.id !== id) return;
        if (!r.stuck && r.judged.some(j => j.verdict === 2)) { h = p; break; }
      }
    } catch (e) { broken(e); return; }
    if (!h) { $('line').innerHTML = 'The chip cannot be sure of a violation here: on this bus its rules are too short for a 60 MHz clock. It can confirm good timing, and it says <b>can’t tell</b> for the rest.'; return; }
    if (h.t < this.a || h.t > this.z) this.pan(h.t - (this.a + this.z) / 2);
    this.sel = { net: h.net, t: h.t, k: h.k, org: h.t };
    const t0 = performance.now(), T = calm.matches ? 0 : 700, from = h.t;
    this.drag = () => {};
    const step = now => {
      const f = T ? Math.min(1, (now - t0) / T) : 1, e = f * f * (3 - 2 * f);
      if (f < 1) { this.pull(Math.round(from + (h.to - from) * e)); requestAnimationFrame(step); } else { this.drag = null; this.pull(h.to); this.again(true); }
    };
    requestAnimationFrame(step);
  },
  nudge(d) { if (!this.sel) this.step(1); this.stop(); this.pull(this.sel.t + d * Math.max(2, Math.round((this.z - this.a) / 160))); },

  // ---- saying what happened
  end(rule, which) { return rule[which].replace(/(\S+) (rise|fall|any)/, (_, l, d) => `${this.label(l)} ${d === 'rise' ? 'rising' : d === 'fall' ? 'falling' : 'changing'}`); },
  label(line) { const n = this.s.nets.find(q => q.line === line || q.name === line); return n ? this.s.label[n.name] || n.name : line; },
  limit(q) { return q.ns >= 1e4 ? `${num(q.ns / 1000, q.ns < 1e5 ? 1 : 0)} µs` : `${num(q.ns)} ns`; },
  talk(live) {
    const r = this.r; if (!r) return;
    let j = this.pin && r.judged.find(q => q.slot === this.pin.slot && Math.abs(q.y - this.pin.y) < 40), text;
    const sum = [0, 0, 0];
    r.judged.forEach(q => sum[q.verdict]++);
    if (this.sel && !this.pin) {
      const near = r.judged.filter(q => q.x === this.sel.t || q.y === this.sel.t), n = this.sel.net, moved = this.sel.t - this.sel.org;
      const bad = near.find(q => q.verdict === 2) || near.find(q => q.verdict === 0) || near[0];
      text = `<i>${this.label(n.name)} edge at ${this.time(this.sel.t)}</i>${moved ? `, pulled ${num(Math.abs(moved) * NS)} ns ${moved < 0 ? 'earlier' : 'later'}` : ''}. `;
      text += bad ? this.explain(bad) : 'No rule judged this edge.';
    } else if (j) text = this.explain(j);
    else {
      let last = null;
      for (const q of r.judged) if (q.at <= this.head) last = q; else break;
      if (live && this.playing) text = last ? this.explain(last) : 'Waiting for the first edge.';
      else {
        const list = [[1, 'pass'], [0, 'can’t tell'], [2, 'violation']].filter(([v]) => sum[v]).map(([v, w]) => `${card(v)}<i>${num(sum[v])} ${v === 2 && sum[v] > 1 ? 'violations' : w}</i>`).join(' &nbsp; ');
        text = `${list}<br>${num(r.judged.length)} verdicts in ${this.time(r.n)} of bus time. ` + (sum[2] ? 'The red bars are the intervals that broke a rule.' : sum[0] ? 'Yellow: too close to the limit, or not enough to go on. Click a bar to see why.' : 'Click a bar for the numbers, or pull an edge.');
      }
    }
    if (text !== this.said || !live) { this.said = text; $('line').innerHTML = text; }
    if (this.fooled && sum[2] && !this.playing) {
      const said = this.s.id === 'uart' ? this.text.map(q => q[2][1]).join('') : '';
      $('line').innerHTML += this.fooled === 'same' ? ' <b>An ordinary decoder notices nothing: it still reads every byte the same.</b>' : ' <b>An ordinary decoder now reads something else</b>';
      if (this.fooled === 'other') $('line').append(said ? `: “${said}”.` : '.');
    }
    if (r.stuck) $('line').innerHTML = 'The Player is waiting for something that never came: your change broke the conversation. ' + $('line').innerHTML;
    this.follow();
  },
  time(c) { const ns = c * NS; return ns < 1e4 ? `${num(ns)} ns` : ns < 1e6 ? `${num(ns / 1000, 2)} µs` : `${num(ns / 1e6, 3)} ms`; },
  explain(j) {
    const q = this.rules[j.row], measured = j.y - j.x, known = j.x > -1e6 && measured > 0 && !(j.flags & 32) && !(j.flags & 3);
    const what = `${card(j.verdict)}<i>${q.doc ? q.doc[0].toUpperCase() + q.doc.slice(1) : q.name}</i>, from ${this.end(q, 'from')} to ${this.end(q, 'to')}: `;
    const rule = `must be at ${q.kind === 'min' ? 'least' : 'most'} ${this.limit(q)}.`;
    if (known) {
      const got = this.time(measured);
      return what + `${got} measured, ${rule} ` + (j.verdict === 1 ? '' : j.verdict === 2 ? 'Broken.' : 'Too close to be sure.');
    }
    const why = j.flags & 32 ? 'longer than the chip’s clock can hold, which settles it' : j.flags & 16 ? 'an event was lost before it' : j.flags & 8 ? 'two edges too close to put in order' : j.x < 0 ? 'the first edge came before the Referee was watching' : 'an edge it cannot trust, perhaps a spike';
    return what + rule + (j.verdict ? ` It was ${why}.` : ` It can’t tell: ${why}.`);
  },
  follow() {  // the line of each program that runs at the cursor
    const t = clamp(Math.floor(this.head), 0, this.r.n - 1), v = this.r.pcs[t];
    [[0, 'rcode', v & 0x7fff], [1, 'pcode', v >>> 16 & 0x7fff]].forEach(([e, id, pc]) => {
      const ln = this.s.lines[e][pc], pre = $(id);
      if (ln === undefined || ln === this.lit[e]) return;
      if (this.lit[e] > 0) pre.children[this.lit[e] - 1]?.classList.remove('on');
      pre.children[ln - 1]?.classList.add('on');
      const y = (ln - 1) * 20, h = pre.clientHeight;
      if (y < pre.scrollTop + 40 || y > pre.scrollTop + h - 60) pre.scrollTop = y - h / 2 + 10;
      this.lit[e] = ln;
    });
  },

  // ---- drawing
  lane(i) { const h = this.tall, y = 34 + i * h; return [y + (h > 100 ? 26 : 15), y + h - 8]; },
  row(i) { return 34 + this.nets.length * this.tall + 14 + i * 25; },
  barAt(x, y) {
    const i = this.rules.findIndex((_, k) => y >= this.row(k) - 2 && y < this.row(k) + 23);
    if (i < 0 || x < this.gut) return null;
    let best = null;
    for (const j of this.r.judged) if (j.row === i) { const a = this.x(Math.max(j.x, this.a - 9)), b = this.x(j.y), d = x < a ? a - x : x > b ? x - b : 0; if (d < 10 && (!best || d < best.d)) best = { d, j }; }
    return best && best.j;
  },
  draw() {
    const c = $('scope'), r = this.r;
    if (!r || !c.clientWidth) return;
    const g = context(c), W = this.W = c.clientWidth, H = c.clientHeight, small = W < 560;
    this.gut = small ? 74 : 186;
    const seenTo = this.playing || this.head < this.z ? this.head : this.z, xh = this.x(seenTo);
    // time along the top
    const w = this.z - this.a, steps = [1, 2, 5].flatMap(m => [1, 10, 100, 1e3, 1e4, 1e5, 1e6].map(p => m * p)).sort((p, q) => p - q), st = steps.find(s => s / NS / w * (W - this.gut) > 82) || 1e6;
    g.font = '500 13px Archivo'; g.fillStyle = SOFT; g.strokeStyle = HAIR; g.lineWidth = 1;
    g.beginPath();
    for (let ns = Math.ceil(this.a * NS / st) * st; ns < this.z * NS; ns += st) {
      const x = this.x(ns / NS); g.moveTo(x + .5, 24); g.lineTo(x + .5, H);
      if (x < W - 44) g.fillText(st >= 1000 ? `${num(ns / 1000)} µs` : ns >= 1000 ? `${num(ns / 1000, st >= 100 ? 1 : 2)} µs` : `${num(ns)} ns`, x + 4, 17);
    }
    g.stroke();
    // the wires
    g.save(); g.beginPath(); g.rect(this.gut, 0, W - this.gut, H); g.clip();
    this.nets.forEach((n, i) => {
      const [top, bot] = this.lane(i), es = this.edges[n.name], bit = 8 + n.bit;
      const from = Math.max(0, Math.floor(this.a)), to = Math.min(r.n - 1, Math.ceil(seenTo));
      let lo = 0, hi = es.length;
      while (lo < hi) { const m = lo + hi >> 1; es[m] <= from ? lo = m + 1 : hi = m; }
      let lv = r.pins[from] >> bit & 1;
      g.beginPath(); g.moveTo(this.gut - 4, lv ? top : bot);
      const dense = (W - this.gut) / w;
      for (let k = lo; k < es.length && es[k] <= to; k++) {
        const x = this.x(es[k]);
        if (dense < .02 && k + 1 < es.length && this.x(es[k + 1]) - x < 1.2) { g.lineTo(x, top); g.lineTo(x, bot); lv = r.pins[es[k]] >> bit & 1; g.moveTo(x, lv ? top : bot); continue; }
        g.lineTo(x, lv ? top : bot); lv = 1 - lv; g.lineTo(x, lv ? top : bot);
      }
      g.lineTo(this.x(to), lv ? top : bot);
      g.strokeStyle = INK; g.lineWidth = w > 60000 ? 1.4 : 2.6; g.lineJoin = 'miter'; g.stroke();
    });
    // where a pulled edge used to be, and the one in hand
    for (const p of this.patches) {
      const i = this.nets.findIndex(n => n.name === p.net), [top, bot] = this.lane(i);
      g.setLineDash([4, 4]); g.strokeStyle = SOFT; g.lineWidth = 1.5; g.beginPath(); g.moveTo(this.x(p.from), top); g.lineTo(this.x(p.from), bot); g.stroke(); g.setLineDash([]);
    }
    for (const h of [this.hot, this.sel]) if (h && h.t <= seenTo) {
      const i = this.nets.indexOf(h.net);
      if (i < 0) continue;
      const [top, bot] = this.lane(i), x = this.x(h.t), y = (top + bot) / 2, R = 10;
      g.beginPath(); g.arc(x, y, R, 0, 7); g.fillStyle = h === this.sel ? INK : '#fff'; g.fill(); g.strokeStyle = INK; g.lineWidth = 2; g.stroke();
      g.strokeStyle = h === this.sel ? '#fff' : INK; g.lineWidth = 1.7; g.beginPath(); g.moveTo(x - 2, y - 3); g.lineTo(x - 5, y); g.lineTo(x - 2, y + 3); g.moveTo(x + 2, y - 3); g.lineTo(x + 5, y); g.lineTo(x + 2, y + 3); g.stroke();
    }
    // the verdicts: one bar per judged interval, on the line of its rule
    const signs = [];
    this.rules.forEach((_, i) => { const y = this.row(i); g.strokeStyle = HAIR; g.lineWidth = 1; g.beginPath(); g.moveTo(this.gut, y + 21.5); g.lineTo(W, y + 21.5); g.stroke(); });
    for (const pass of [1, 0, 2]) for (const j of r.judged) {  // (violations last, so that none hides)
      if (j.verdict !== pass || j.y < this.a || j.x > this.z || j.at > seenTo + 30) continue;
      const y = this.row(j.row), x0 = this.x(Math.max(j.x, this.a - 20)), x1 = this.x(j.y), ww = Math.max(x1 - x0, 2.5);
      g.fillStyle = COLOR[j.verdict]; g.fillRect(x1 - ww, y + 2, ww, 17);
      if (this.pin && this.pin.slot === j.slot && Math.abs(this.pin.y - j.y) < 40) { g.strokeStyle = INK; g.lineWidth = 2; g.strokeRect(x1 - ww, y + 2, ww, 17); }
      if (ww > 15) signs.push([j.verdict, x1 - 9, y + 10.5]);
      const wide = this.time(j.y - j.x);
      if (ww > 88 && j.x >= 0 && !(j.flags & 32)) { g.fillStyle = INK; g.font = '600 13px Archivo'; g.fillText(wide, Math.max(x0, this.gut) + 6, y + 15); }
    }
    g.strokeStyle = INK; g.lineWidth = 1.8;
    for (const [v, x, y] of signs) {
      g.beginPath();
      if (v === 1) { g.moveTo(x - 4, y); g.lineTo(x - 1, y + 3.4); g.lineTo(x + 4, y - 4); }
      else if (v === 2) { g.moveTo(x - 3.6, y - 3.6); g.lineTo(x + 3.6, y + 3.6); g.moveTo(x + 3.6, y - 3.6); g.lineTo(x - 3.6, y + 3.6); }
      else { g.moveTo(x - 3, y - 2.4); g.quadraticCurveTo(x - 2.6, y - 5.4, x, y - 5.4); g.quadraticCurveTo(x + 3, y - 5.2, x + 3, y - 2.8); g.quadraticCurveTo(x + 2.6, y - .6, x, y + 1.6); g.moveTo(x, y + 3.6); g.lineTo(x, y + 5.4); }
      g.stroke();
    }
    // what an ordinary decoder reads
    if (this.text.length) {
      g.font = '600 13px Archivo'; g.fillStyle = INK;
      let last = -1e9;
      const big = this.tall > 100, y = this.lane(0)[0] - (big ? 9 : 5);
      if (big) g.font = '640 17px Archivo';
      for (const [a, z, t] of this.text) {
        if (z > seenTo || a > this.z || z < this.a) continue;
        const x = a === z ? this.x(a) + 3 : (this.x(Math.max(a, this.a)) + this.x(Math.min(z, this.z))) / 2, tw = g.measureText(t).width, x0 = a === z ? x : x - tw / 2;
        if (x0 < last + 8) continue;
        g.fillStyle = '#fff'; g.fillRect(x0 - 4, y - (big ? 15 : 11), tw + 8, big ? 19 : 14); g.fillStyle = INK; g.fillText(t, x0, y); last = x0 + tw;
      }
    }
    // the cursor
    if (seenTo < this.z) { g.strokeStyle = INK; g.lineWidth = 1.5; g.beginPath(); g.moveTo(xh, 22); g.lineTo(xh, H); g.stroke(); g.fillStyle = INK; g.beginPath(); g.moveTo(xh - 6, 20); g.lineTo(xh + 6, 20); g.lineTo(xh, 29); g.fill(); }
    g.restore();
    // names on the left
    g.fillStyle = INK;
    this.nets.forEach((n, i) => { const [top, bot] = this.lane(i); g.font = '660 16px Archivo'; g.fillText(this.s.label[n.name] || n.name, small ? 10 : 24, (top + bot) / 2 + 6); });
    this.rules.forEach((q, i) => {
      const y = this.row(i) + 15, name = q.name.replace(/_/g, ' '), lim = `${q.kind === 'min' ? '≥' : '≤'} ${this.limit(q)}`;
      g.font = '560 13.5px Archivo'; g.fillStyle = INK; g.fillText(name, small ? 10 : 24, y);
      if (!small) { g.textAlign = 'right'; g.fillStyle = SOFT; g.font = '460 13.5px Archivo'; g.fillText(lim, this.gut - 14, y); g.textAlign = 'left'; }
    });
    this.drawMap();
  },
  drawMap() {
    const c = $('map'), g = context(c), W = c.clientWidth, H = c.clientHeight, r = this.r, k = W / r.n;
    g.fillStyle = STRIP; g.fillRect(0, 0, W, H);
    const a = this.a * k, z = this.z * k;
    g.fillStyle = '#fff'; g.fillRect(a, 0, Math.max(z - a, 3), H);
    for (const v of [1, 0, 2]) { g.fillStyle = COLOR[v]; for (const j of r.judged) if (j.verdict === v) g.fillRect(j.y * k - 1, v === 1 ? 14 : 8, v === 1 ? 1.6 : 2.6, v === 1 ? H - 22 : H - 14); }
    g.strokeStyle = INK; g.lineWidth = 2; g.strokeRect(a + 1, 1, Math.max(z - a - 2, 3), H - 2);
    if (this.head < this.z) { g.lineWidth = 1.5; g.beginPath(); g.moveTo(this.head * k, 0); g.lineTo(this.head * k, H); g.stroke(); }
  },
};

// ---------------------------------------------------------------------------------------------------- 5. the die

const die = {
  head: 0, playing: false, only: -1,
  names: { edges: ['Edge time stamps', 'notes the clock tick of every edge'], snapshot: ['Snapshot', 'freezes those times at one instant'], verdict: ['Verdict', 'compares an interval with its limit'], counters: ['Counters', 'pass, violation and can’t tell, for 16 rules'], referee: ['Referee engine', 'runs the judging program'], player: ['Player engine', 'runs the talking program'], host: ['Serial port and pins', 'loads programs, reads verdicts'] },
  async start(d) {
    this.d = d;
    this.img = new Image(); this.img.src = 'data:image/webp;base64,' + $('x-dieimg').textContent; await this.img.decode();
    const count = d.blocks.map((_, i) => [...d.block].filter(c => +c === i).length);
    d.blocks.forEach((b, i) => {
      const e = html('button', { textContent: this.names[b][0], title: `${count[i]} flip-flops: ${this.names[b][1]}` });
      e.setAttribute('aria-pressed', 'false');
      e.onclick = () => { this.only = this.only === i ? -1 : i; [...$('blocks').children].forEach((q, k) => q.setAttribute('aria-pressed', String(k === this.only))); this.draw(); };
      $('blocks').append(e);
    });
    this.count = count;
    $('drun').onclick = () => this.playing ? this.stop() : this.go();
    addEventListener('resize', () => this.draw());
    new IntersectionObserver(es => { this.there = es[0].isIntersecting; if (this.there && !this.began && !calm.matches) { this.began = true; this.go(); } if (!this.there) this.stop(); }, { threshold: .35 }).observe($('layout'));
    this.draw();
  },
  run(s) {
    this.r = s.r; this.s = s.s;
    const at = s.r.judged.map(j => j.at), gaps = at.slice(1).map((t, i) => t - at[i]).filter(g => g > 20).sort((a, b) => a - b);
    this.rate = clamp((gaps[gaps.length >> 1] || 100) / 1.1, 60, 1500);  // clocks a second: a verdict about every second
    this.first = Math.max(0, (at[0] || 0) - this.rate * 1.2);
    this.head = this.first;
    if (this.d) this.draw();
  },
  go() {
    if (!this.r) return;
    this.playing = true; $('drun').textContent = 'Pause'; $('drun').setAttribute('aria-pressed', 'true');
    let last = 0;
    const step = now => {
      if (!this.playing) return;
      if (last) this.head += (now - last) / 1000 * this.rate;
      last = now;
      if (this.head >= this.r.offsets.length - 2) this.head = this.first;
      this.draw(); requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  },
  stop() { this.playing = false; $('drun').textContent = 'Play'; $('drun').setAttribute('aria-pressed', 'false'); },
  draw() {
    const c = $('layout'), d = this.d;
    if (!d || !this.img.complete || !c.clientWidth) return;
    const g = context(c), W = c.clientWidth, H = c.clientHeight, k = W / d.die[0], small = W < 900;
    g.globalAlpha = this.only < 0 ? .72 : .4; g.globalCompositeOperation = 'lighter'; g.drawImage(this.img, 0, 0, W, H); g.globalCompositeOperation = 'source-over'; g.globalAlpha = 1;
    const r = this.r, t = Math.floor(this.head);
    // the two program memories
    for (const e of ['referee', 'player']) {
      const [x, y] = d.sram[e], w = 236.8 * k, h = 191.34 * k, px = x * k, py = H - y * k - h;
      g.strokeStyle = 'rgb(255 255 255 / 55%)'; g.lineWidth = 1; g.strokeRect(px + .5, py + .5, w, h);
      g.fillStyle = '#fff'; g.font = `600 ${small ? 11 : 15}px Archivo`;
      g.fillText(e === 'referee' ? 'Referee’s program' : 'Player’s program', px + 10, py + (small ? 18 : 24));
      g.font = `440 ${small ? 10 : 13.5}px Archivo`; g.fillStyle = '#b4b8be'; g.fillText('512 words of memory', px + 10, py + (small ? 32 : 43));
      if (r && !small) {  // the instruction it is handing out right now
        const n = e === 'referee' ? 0 : 1, pc = r.pcs[t] >>> 16 * n & 0x7fff, ln = this.s.lines[n][pc], txt = this.s.text[n];
        g.save(); g.beginPath(); g.rect(px, py, w - 6, h); g.clip();
        for (let q = -1; q <= 1; q++) { g.fillStyle = q ? '#83888f' : '#fff'; g.font = '400 11.5px "Martian Mono"'; g.fillText((txt[ln - 1 + q] || '').split(';')[0].replace(/\s+/g, ' ').trim(), px + 10, py + h - 52 + (q + 1) * 18); }
        g.restore();
      }
    }
    const cw = Math.max(4, 12.5 * k), ch = Math.max(2.6, 3.78 * k), at = i => [d.x[i] * k, H - d.y[i] * k - ch];
    g.fillStyle = this.only < 0 ? 'rgb(255 255 255 / 17%)' : 'rgb(255 255 255 / 42%)';
    for (let i = 0; i < d.x.length; i++) if (this.only < 0 || +d.block[i] === this.only) { const [x, y] = at(i); g.fillRect(x, y, cw, ch); }
    if (!r) return;
    const back = Math.round(clamp(this.rate * .4, 40, 400)), glow = new Map();
    for (let q = Math.max(0, t - back); q <= t && q < r.offsets.length - 1; q++) for (let o = r.offsets[q]; o < r.offsets[q + 1]; o++) glow.set(r.toggles[o], q);
    let v = null;
    for (const j of r.judged) if (j.at <= t && j.at > t - this.rate * .5) v = j;
    for (const [i, q] of glow) {
      const b = d.blocks[+d.block[i]];
      if (this.only >= 0 && +d.block[i] !== this.only) continue;
      const age = (t - q) / back, [x, y] = at(i), hot = v && q >= v.at - 1 && (b === 'verdict' || b === 'counters');
      g.globalAlpha = (1 - age) ** 1.6;
      g.fillStyle = hot ? COLOR[v.verdict] : '#fff';
      const grow = hot ? 3 : 1.2 * (1 - age);
      g.fillRect(x - grow, y - grow, cw + 2 * grow, ch + 2 * grow);
    }
    g.globalAlpha = 1;
    const n = this.only < 0 ? 0 : this.count[this.only];
    $('dclock').textContent = this.only >= 0 ? `${n} flip-flops: ${this.names[d.blocks[this.only]][1]}` : `${this.s.name}, ${stage.time(t)}. Slowed down ${num(Math.round(60e3 / this.rate))},000 times.`;
  },
};

// ------------------------------------------------------------------------------------------------------- start

(async () => {
  try {
    chip.start();
    document.fonts.load('860 100px Archivo').then(() => call.fitWord());
    const text = new TextDecoder(), [wasm, boot, data, layout] = await Promise.all(['x-wasm', 'x-boot', 'x-data', 'x-die'].map(unzip));
    const d = JSON.parse(text.decode(data));
    await chip.ask('boot', { wasm, boot, data: d });
    await document.fonts.ready;
    call.start(d.pulse); twins.start(); race.start(); stage.start(d.scenarios);
    await die.start(JSON.parse(text.decode(layout)));
    document.documentElement.dataset.ready = '1';
  } catch (e) { broken(e); }
})();

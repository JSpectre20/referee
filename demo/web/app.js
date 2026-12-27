// SPDX-License-Identifier: Apache-2.0
// The page around the chip. Everything that says PASS, VIOLATION or CAN'T TELL here was read from the simulated chip
// (engine.js, in a worker); this file draws and asks.
'use strict';
const $ = id => document.getElementById(id);
const NS = 1000 / 60;  // one clock tick in nanoseconds
const INK = '#121315', SOFT = '#5b5f66', HAIR = '#d5d8db', STRIP = '#eef0f1';
const COLOR = ['#ffcb05', '#16c3a0', '#ff5038'], WORD = ['Can’t tell', 'Pass', 'Violation'];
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
addEventListener('keydown', () => { document.documentElement.dataset.keys = '1'; }, true);
addEventListener('pointerdown', () => { delete document.documentElement.dataset.keys; }, true);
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
    const m = /^#pulse=(\d+(?:\.\d+)?),(\d+)$/.exec(location.hash);
    const target = m ? clamp(+m[1], 30, 560) : 247;
    if (m) this.i = this.index(+m[2]);
    this.judge = latest(a => chip.ask('pulse', a), (r, a) => this.answer(r, a));
    this.paint = latest(a => chip.ask('zones', a), z => { this.zones = z.map(([w, v]) => [w * NS, v]); this.draw(); });
    this.build();
    addEventListener('resize', () => { this.fitWord(); this.fit(); });
    this.draw(); this.i = this.index(this.limit); this.zone();
    if (calm.matches || m) this.set(target); else this.enter(target);
  },
  index(ns) { return clamp(Math.round((ns - this.data.limits[0].ns) / 5), 14, Math.min(80, Math.floor(((this.max || 560) - 138) / 5))); },
  fit() {  // a narrower window may have no room for this pulse or this rule
    this.draw();
    const i = this.index(this.limit), moved = i !== this.i || this.w > this.max;
    this.i = i;
    if (moved) { this.zone(); this.set(this.w, true); }
  },
  zone() { this.paint({ limit: this.i, from: 1.5, to: 37, step: 0.25 }); },
  enter(target) {  // the one entrance: too short, long enough, and back to where nobody can tell
    this.set(target, true);
    const way = [[.9, target], [1.7, 158], [2.3, 158], [3.4, 392], [3.9, 392], [4.9, target]], t0 = performance.now();
    const step = now => {
      if (this.touched) return;
      const t = (now - t0) / 1000, k = way.findIndex(q => q[0] > t);
      if (k < 0) return this.set(target, true);
      if (k > 0) { const [ta, a] = way[k - 1], [tb, b] = way[k], x = (t - ta) / (tb - ta); this.set(a + (b - a) * x * x * (3 - 2 * x), true); }
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  },
  set(w, quiet) {
    this.w = Math.round(clamp(w, 30, this.max || 560) * 10) / 10;
    this.draw();
    this.judge({ limit: this.i, rise: 0.25, fall: 0.25 + this.w / NS, w: this.w, quiet });
  },
  setLimit(ns) {
    const i = this.index(ns);
    if (i === this.i) return;
    this.i = i;
    this.draw(); this.zone();
    this.judge({ limit: i, rise: 0.25, fall: 0.25 + this.w / NS, w: this.w });
  },
  answer(r, a) {
    const lim = this.data.limits[a.limit].ns, d = a.w - lim, v = r.verdict;
    if (v !== this.v || !this.told) {
      this.v = v;
      $('call').dataset.verdict = v;
      document.querySelector('meta[name=theme-color]').content = COLOR[v];
      this.fitWord();
    }
    this.told = true;
    const yes = r.samples * NS >= lim - 1e-6, right = yes === (d >= 0);
    $('says').textContent = v ? ['', 'Certainly long enough.', 'Certainly too short.'][v] : a.w < 100 ? 'So short, it may be a spike.' : Math.abs(d) < NS ? 'Too close to call.' : 'Inside its safety margin.';
    $('other').textContent = `${yes ? 'Long enough.' : 'Too short.'} ${right ? 'Correct.' : 'Wrong!'}`;
    if (this.touched && !a.quiet) {
      if (this.lastw !== a.w || this.lasti !== a.limit) {
        this.tried = (this.tried || 0) + 1; this.fouls = this.fouls || [0, 0];
        if (v && (v === 1) !== (d >= 0)) this.fouls[0]++;
        if (!right) this.fouls[1]++;
      }
      this.lastw = a.w; this.lasti = a.limit;
      if (this.tried > 2) $('dare').innerHTML = `<b>Can you catch it out?</b> ${num(this.tried)} pulses so far. Wrong: Referee <b>${this.fouls[0]}</b>, the yes-or-no checker <b>${this.fouls[1]}</b>.${this.fouls[1] || this.tried < 9 ? '' : ` Try just under ${lim} ns.`}`;
      clearTimeout(this.later); this.later = setTimeout(() => history.replaceState(null, '', `#pulse=${num(a.w, 1, 0)},${lim}`), 400);
    }
  },
  fitWord() {
    // Every word is set as wide as the line allows, on the same height: narrow letters for a long word, broad ones for a
    // short one. On an upright screen, one word a line.
    const p = $('word'), up = innerWidth < innerHeight * .95 && innerWidth < 1000, room = p.clientWidth;
    p.style.fontSize = ''; p.classList.toggle('two', up);
    p.replaceChildren(...(up ? WORD[this.v].split(' ') : [WORD[this.v]]).map(t => html('span', { textContent: t })));
    const base = parseFloat(getComputedStyle(p).fontSize);
    for (const s of p.children) {
      let lo = 62, hi = 125;
      for (let k = 0; k < 7; k++) { const mid = (lo + hi) / 2; s.style.fontStretch = mid + '%'; s.offsetWidth > room ? hi = mid : lo = mid; }
      s.style.fontStretch = lo + '%';
      if (s.offsetWidth > room) s.style.fontSize = base * room / s.offsetWidth + 'px';
      s.style.marginLeft = { C: '-.03em', P: '-.078em', V: '0', T: '-.012em' }[s.textContent[0].toUpperCase()];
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
        e.preventDefault(); g.focus({ preventScroll: true });
      });
      g.addEventListener('keydown', e => {
        const s = { ArrowLeft: -1, ArrowRight: 1, ArrowDown: -1, ArrowUp: 1, PageDown: -20, PageUp: 20 }[e.key];
        const end = { Home: 0, End: 1e4 }[e.key];
        if (s || end !== undefined) { this.touched = true; e.preventDefault(); set(s ? get() + s * (g === this.g.rule ? 5 : e.shiftKey ? 10 : 1) : end); }
      });
    };
    grab(this.g.end, 'End of the pulse, nanoseconds', () => this.w, w => this.set(w));
    grab(this.g.rule, 'Shortest allowed pulse, nanoseconds', () => this.limit, w => this.setLimit(w));
  },
  draw() {
    const svg = $('wire'), W = svg.clientWidth, H = svg.clientHeight, g = this.g, small = W < 700;
    if (!W) return;
    const span = small ? 430 : 620, lead = small ? 24 : 70, off = this.w - this.limit;
    $('truth').textContent = Math.abs(off) < .05 ? 'Exactly long enough.' : `${off < 0 ? 'Too short' : 'Long enough'} by ${num(Math.abs(off), Math.abs(off) < 10 ? 1 : 0, 0)} ns.`;
    if ($('rule')) $('rule').textContent = this.limit;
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
      const xa = a ? this.x(z[a][0]) : this.x(0), xb = b < z.length ? this.x(z[b][0]) : W;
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
    const fs = small ? 34 : 52, tw = fs * 3.1, inside = xf - xr > tw + (small ? 34 : 40);
    let nx = mid - (small ? 10 : 0);
    if (Math.abs(nx - xl) < tw / 2 + 12) {  // not across the rule: beside it, on the roomier side
      const l = xl - tw / 2 - 14, r = xl + tw / 2 + 14, okL = l - tw / 2 > xr + 8, okR = r + tw / 2 < xf - 26;
      if (okL || okR) nx = okL && (!okR || nx <= xl) ? l : r;
    }
    el('text', { x: inside ? nx : xf + 32, y: ny, 'text-anchor': inside ? 'middle' : 'start', 'font-size': fs, 'font-weight': 700, 'letter-spacing': '-.01em', fill: INK, stroke: '#fff', 'stroke-width': 12, 'paint-order': 'stroke' }, g.size).textContent = `${num(this.w, Math.abs(off) < 1 ? 1 : 0, 0)} ns`;
    // its end, to be pulled
    const cy = (hi + floor) / 2;
    el('path', { d: `M${xf} ${floor}V${H - zh}`, stroke: INK, 'stroke-width': 1.5 }, g.end);
    el('path', { d: `M${xf - 7} ${H - zh - 9}h14l-7 9z`, fill: INK }, g.end);
    el('rect', { x: xf - 26, y: hi - 10, width: 52, height: floor - hi + 40, fill: 'transparent' }, g.end);
    el('circle', { class: 'ring', cx: xf, cy, r: 21, fill: INK, stroke: '#fff', 'stroke-width': 3 }, g.end);
    el('path', { d: `M${xf - 5} ${cy - 6}l-6 6 6 6M${xf + 5} ${cy - 6}l6 6-6 6`, fill: 'none', stroke: '#fff', 'stroke-width': 2.4 }, g.end);
    const aria = (n, v, a, b) => { n.setAttribute('aria-valuenow', Math.round(v)); n.setAttribute('aria-valuemin', a); n.setAttribute('aria-valuemax', b); n.setAttribute('aria-valuetext', `${Math.round(v)} nanoseconds`); };
    aria(g.end, this.w, 30, Math.round(this.max)); aria(g.rule, this.limit, 170, 500);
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
    const edge = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--edge-px')) || Math.min(72, Math.max(18, W * .044)), left = small ? 14 : edge, right = small ? 14 : edge + 268;
    this.n = 17.6;
    this.k = (W - left - right) / (this.n + 1.2);
    const x = t => left + (t + 1.2) * this.k, rows = small ? [72, 208] : [62, 212], h = small ? 62 : 84;
    const looks = this.p.map(([r, f]) => Array.from({ length: 19 }, (_, t) => t - 1).map(t => r < t && t <= f));
    let same = true;
    looks[0].forEach((v, i) => { if (v !== looks[1][i]) same = false; });
    let d = '';
    for (let t = -1; t <= 17; t++) d += `M${x(t)} ${rows[0] - 22}V${rows[1] + h + 12}`;
    el('path', { d, stroke: INK, 'stroke-width': 1, opacity: .22 }, b);
    el('text', { x: left, y: H - 14, 'font-size': 15, fill: INK }, b).textContent = small ? 'Rule: 250 ns or more. Lines: the chip looks.' : 'The rule: high for at least 250 ns. Each line is one look, 16.7 ns apart.';
    this.p.forEach(([r, f], k) => {
      const y = rows[k], lo = y + h, ns = (f - r) * NS, ok = ns >= 250 - 1e-9;
      el('path', { d: `M${x(-1.2)} ${lo}H${x(r)}V${y}H${x(f)}V${lo}H${x(this.n)}`, fill: 'none', stroke: INK, 'stroke-width': small ? 4 : 5.5 }, b);
      looks[k].forEach((v, i) => el('circle', { cx: x(i - 1), cy: v ? y : lo, r: small ? 4.2 : 7, fill: v ? INK : '#fff', stroke: INK, 'stroke-width': small ? 1.8 : 2.5 }, b));
      const n = looks[k].filter(Boolean).length, tx = small ? left : W - right + 26, ty = small ? y - 32 : y + 14;
      const t1 = el('text', { x: tx, y: ty, 'font-size': small ? 16 : 20.5, 'font-weight': 660, fill: INK }, b);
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
        g.setAttribute('aria-valuemin', e ? 0 : -15); g.setAttribute('aria-valuemax', 285); g.setAttribute('aria-valuenow', num(t * NS, 1)); g.setAttribute('aria-valuetext', `${num(t * NS, 1)} nanoseconds after the first look`);
      });
    });
    const ok = this.p.map(([r, f]) => (f - r) * NS >= 250 - 1e-9), n = looks.map(l => l.filter(Boolean).length), v = this.v;
    $('twinsay').textContent = n[0] === n[1]
      ? ok[0] !== ok[1] ? 'The same looks, and only one pulse is long enough. Whoever must answer yes or no is wrong about one of them. Referee has a third answer.'
        : `Both are high at ${n[0]} looks. Drag an end: until a dot changes, no checker with this clock can notice.`
      : v[0] || v[1] ? `${n[0]} looks against ${n[1]}. ${v[0] && v[1] ? 'Both are' : 'One is'} far enough from the rule to be certain.`
        : `${n[0]} looks against ${n[1]}: the chip sees the difference, but both are still inside its margin. Drag further.`;
  },
};

// ------------------------------------------------------------------------------------------- 3. a thousand calls

const race = {
  lo: 130, hi: 480, bins: 35, n: 0, clocks: 0,
  start() {
    this.b = Array.from({ length: this.bins }, () => ({ r: [0, 0, 0], ok: [0, 0], no: 0 }));
    this.wrong = [0, 0]; this.kind = [0, 0]; this.cant = 0;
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
          if (yes === ok) b.ok[yes ? 1 : 0]++; else { b.no++; this.wrong[1]++; this.kind[yes ? 0 : 1]++; }
        }
      };
      if (calm.matches) { add(0, count); this.draw(); this.say(); }
      else await new Promise(done => {
        const t0 = performance.now(), T = first ? 2600 : 1300;
        let at = 0;
        const step = now => {
          const to = Math.min(count, Math.round(count * clamp((now - t0) / T, 0, 1)));  // (a frame can be dated before t0)
          add(at, to); at = to; this.draw(); this.say();
          at < count ? requestAnimationFrame(step) : done();
        };
        requestAnimationFrame(step);
      });
    } catch (e) { broken(e); }
    this.busy = false; $('more').disabled = $('lots').disabled = false;
  },
  say() {
    const [a, b] = this.kind, some = (n, one, more) => `${num(n)} ${n === 1 ? one : more}`;
    $('tallychip').innerHTML = `<b>${num(this.wrong[0])}</b><strong>wrong from the Referee.</strong> ${this.n ? `It said can’t tell ${num(this.cant)} times.` : ''}`;
    $('tallyother').innerHTML = `<b>${num(this.wrong[1])}</b><strong>wrong from the yes-or-no checker.</strong> ${this.wrong[1] ? `${some(a, 'fault', 'faults')} let through${b ? `, ${some(b, 'good pulse', 'good pulses')} blamed` : ''}.` : ''}`;
    $('total').textContent = this.n ? `${num(this.n)} pulses judged here, in your browser` : '';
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
    for (const [t, y] of [['Referee', 14], ['Yes-or-no checker: counts its looks', y1 + 28]]) { g.fillStyle = '#fff'; g.fillRect(0, y - 14, g.measureText(t).width + 6, 18); g.fillStyle = INK; g.fillText(t, 0, y); }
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
      const i = list.findIndex(q => q.id === this.id), n = list.length, to = { ArrowDown: i + 1, ArrowRight: i + 1, ArrowUp: i - 1 + n, ArrowLeft: i - 1 + n, Home: 0, End: n - 1 }[e.key];
      if (to !== undefined) { e.preventDefault(); box.focus({ preventScroll: true }); this.pick(list[to % n].id); }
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
      const go = q => { if (!this.r) return; const w = this.z - this.a, t = q.offsetX / m.clientWidth * this.r.n; this.view(t - w / 2, t + w / 2); };
      go(e); m.onpointermove = go; m.onpointerup = m.onpointercancel = () => { m.onpointermove = null; };
    });
    $('run').onclick = () => this.playing ? this.stop() : this.go();
    $('in').onclick = () => this.zoom(.6); $('out').onclick = () => this.zoom(1 / .6);
    $('fit').onclick = () => this.r && this.view(0, this.r.n);
    $('next').onclick = () => this.step(1); $('prev').onclick = () => this.step(-1);
    $('early').onclick = () => this.nudge(-1); $('late').onclick = () => this.nudge(1);
    $('break').onclick = () => this.spoil();
    $('undo').onclick = () => { this.stop(); this.patches = []; this.sel = this.pin = null; this.again(true); this.address(); };
    addEventListener('hashchange', () => { const h = location.hash.slice(1).split('?')[0]; if (/^pulse=/.test(h) || list.some(q => q.id === h)) location.reload(); });
    $('vcd').onclick = () => this.save();
    $('code').open = innerWidth > 1080;
    $('code').addEventListener('toggle', () => { this.lit = [-1, -1]; for (const q of ['pcode', 'rcode']) $(q).querySelector('.on')?.classList.remove('on'); if (this.r) this.follow(); });
    addEventListener('resize', () => this.draw());
    this.ask = latest(a => chip.ask('play', { id: a.id, options: { actions: a.actions, patches: a.patches, flops: a.flops } }), (r, a) => this.got(r, a));
    const [id, more] = location.hash.slice(1).split('?'), named = list.some(s => s.id === id), q = new URLSearchParams(more);
    this.pick(named ? id : 'uart', true, q.get('say'), (q.get('pull') || '').split('_').map(x => x.split('.')).filter(x => x.length === 3).slice(0, 20));
    if (named) $('speak').scrollIntoView();
  },
  pick(id, first, say, pulls) {
    const s = this.s = this.list.find(q => q.id === id);
    if (this.id) $('p-' + this.id).setAttribute('aria-selected', 'false');
    this.id = id;
    const item = $('p-' + id), box = $('list');
    item.setAttribute('aria-selected', 'true'); box.setAttribute('aria-activedescendant', 'p-' + id);
    if (item.offsetTop < box.scrollTop || item.offsetTop + item.offsetHeight > box.scrollTop + box.clientHeight) box.scrollTop = item.offsetTop - 60;
    if (box.scrollWidth > box.clientWidth) box.scrollLeft = item.offsetLeft - 20;
    $('pname').textContent = s.name; $('pwhat').textContent = `${s.what}. ${s.rate}.`.replace('..', '.');
    this.stop(); this.r = null;  // nothing to draw until the chip has run it
    this.base = this.asked = null;
    this.patches = []; this.custom = null; this.sel = this.hot = this.pin = null; this.fresh = true;
    this.rules = s.rules.filter(q => q.judged);
    this.nets = s.nets.filter(n => !s.hide.includes(n.name));
    this.form(say);
    if (pulls && pulls.length) this.asked = pulls.map(([net, from, to]) => ({ net, from: Math.round(+from), to: Math.round(+to) }));
    for (const [e, pre, file] of [[1, 'pcode', 'pfile'], [0, 'rcode', 'rfile']]) {
      $(pre).replaceChildren(...s.text[e].map(t => { const [, code, rem] = /^([^;]*)(;.*)?$/.exec(t); return html('div', {}, code || ' ', ...(rem ? [html('span', { textContent: rem })] : [])); }));
      $(pre).scrollTop = 0;
      $(file).textContent = e ? s.program : `made from ${s.contract}`;
    }
    this.lit = [-1, -1];
    $('scope').style.height = this.height() + 'px';
    this.floodless(); this.blank();
    this.again(true);
    if (!first) this.address();
  },
  get tall() {  // the height of a lane: what the rules leave of a canvas that keeps its size from one protocol to the next
    return clamp((392 - 68 - this.rules.length * 25) / this.nets.length, 46, 128);
  },
  height() { return 34 + this.nets.length * this.tall + 20 + this.rules.length * 25 + 14; },
  address() {
    const q = [];
    if (this.typed) q.push('say=' + encodeURIComponent(this.typed));
    if (this.patches.length) q.push('pull=' + encodeURIComponent(this.patches.map(p => [p.net, p.from, p.to].join('.')).join('_')));
    history.replaceState(null, '', '#' + this.id + (q.length ? '?' + q.join('&') : ''));
  },
  blank() {
    const g = context($('scope')); this.W = $('scope').clientWidth; this.names(g);
    context($('map')); $('line').textContent = 'Loading the program into the chip.'; this.said = '';
  },
  again(flops) { this.ask({ id: this.id, actions: this.custom, patches: this.wires(), flops }); },
  // The stretches where the wire must differ from the untouched run, now that some edges have moved
  wires() {
    const out = [];
    for (const n of this.nets) {
      const mine = this.patches.filter(p => p.net === n.name);
      if (!mine.length || !this.base) continue;
      const was = this.base.edges[n.name], now = was.map(t => { const p = mine.find(q => q.from === t); return p ? p.to : t; }).sort((p, q) => p - q);
      const lo = Math.min(...mine.map(p => Math.min(p.from, p.to))), hi = Math.max(...mine.map(p => Math.max(p.from, p.to)));
      const at = (list, t) => (this.base.level[n.name] + list.filter(e => e <= t).length) & 1, cuts = [...new Set([...was, ...now])].filter(t => t >= lo && t <= hi).sort((p, q) => p - q);
      for (let i = 0; i + 1 < cuts.length; i++) if (at(was, cuts[i]) !== at(now, cuts[i])) out.push([n.bit, cuts[i], cuts[i + 1], at(now, cuts[i])]);
    }
    return out.slice(0, 60);
  },
  edgesOf(r) {
    const all = {};
    for (const n of this.nets) { const out = all[n.name] = [], b = 8 + n.bit; for (let t = 1; t < r.n; t++) if ((r.pins[t] ^ r.pins[t - 1]) >> b & 1) out.push(t); }
    return all;
  },
  got(r, a) {
    if (a.id !== this.id) return;
    const edges = this.edgesOf(r);
    if (!a.patches.length && this.asked) {  // pulls that came with the address: now their edges are known
      this.keep(r, edges);
      for (const { net, from, to } of this.asked) {
        const es = edges[net], k = es ? es.indexOf(from) : -1;
        if (k < 0 || !Number.isFinite(to) || !(this.nets.find(n => n.name === net).ch >= 0)) continue;
        this.patches.push({ net, from, to: clamp(to, k ? es[k - 1] + 3 : 1, k + 1 < es.length ? es[k + 1] - 3 : r.n - 2) });
      }
      this.asked = null;
      if (this.patches.length) return this.again(true);
    }
    this.r = r; this.edges = edges;
    const slot = Object.fromEntries(this.rules.map((q, i) => [q.slot, i]));
    r.judged.forEach(j => { j.row = slot[j.slot]; });
    r.judged = r.judged.filter(j => j.row !== undefined);
    const end = this.rules.map(() => -1e9);  // (intervals that share their first edge: draw each from where the last one ended)
    for (const j of r.judged) { j.from = j.x < end[j.row] && j.y > end[j.row] ? end[j.row] + 1 : j.x; end[j.row] = Math.max(end[j.row], j.y); }
    this.text = this.decode();
    const read = this.text.map(q => q[2]).join(' ');
    if (!a.patches.length) this.keep(r, edges, read);
    this.read = read;
    if (a.flops) this.rule(a.patches.length > 0);
    if (this.fresh) {
      this.fresh = false;
      const busy = this.nets.map(n => this.edges[n.name]).sort((p, q) => q.length - p.length)[0], narrow = this.W && this.W < 560;
      // open on the first stretch where the bus is busy, not on a wait for the host
      const tight = m => {  // the shortest stretch of m edges -> [its first edge, its length]
        const n = Math.min(m, busy.length - 1), w = busy.slice(0, busy.length - n).map((t, i) => busy[i + n] - t), least = Math.min(...w);
        return [w.findIndex(v => v <= least * 1.3), n, least / n];
      };
      const many = tight(narrow ? 11 : 24), one = tight(narrow ? 9 : 15), [i0, n] = many[2] > 1.7 * one[2] ? one : many;
      const a0 = busy[i0], z0 = busy[i0 + n], pad = (z0 - a0) * .06;
      this.view(a0 - pad * 1.6, z0 + pad);
      this.head = calm.matches ? this.z : this.a;
      if (this.patches.length || calm.matches) this.head = this.z;
      else if (this.visible) this.go(true);
      else { this.head = this.z; seen($('scope'), () => { this.visible = true; if (this.r && !this.patches.length) { this.head = this.a; this.go(true); } }, '-20% 0px'); }
    }
    const had = [$('break'), $('undo')].includes(document.activeElement);
    $('undo').hidden = !this.patches.length; $('break').hidden = !$('undo').hidden;
    if (had) (this.patches.length ? $('undo') : $('break')).focus({ preventScroll: true });
    if (a.flops) die.run(this);
    this.talk(); this.draw();
  },

  keep(r, edges, read) {  // the untouched run, to compare with
    if (read === undefined) { const now = this.r; this.r = r; read = this.decode().map(q => q[2]).join(' '); this.r = now; }
    this.clean = read;
    this.base = { edges: structuredClone(edges), level: Object.fromEntries(this.nets.map(n => [n.name, r.pins[0] >> 8 + n.bit & 1])) };
    const own = new Set(this.rules.map(q => q.slot));
    this.cleanSum = r.judged.filter(j => own.has(j.slot)).reduce((c, j) => (c[j.verdict]++, c), [0, 0, 0]);
  },
  // The card again: after the visitor's own edit the whole section takes the colour of the ruling
  rule(edited) {
    const j = this.r.judged, sum = j.reduce((c, q) => (c[q.verdict]++, c), [0, 0, 0]);
    this.ruled = null;
    if (!edited) return this.floodless();
    // Only what the chip said gives a colour. If the pull left it fewer intervals to judge, that is no verdict.
    const v = sum[2] ? 2 : sum[0] > this.cleanSum[0] ? 0 : sum[1] < this.cleanSum[1] ? 'none' : 1;
    $('speak').dataset.verdict = v; $('ruling').hidden = false; $('ruling').dataset.verdict = v;
    let say = { 0: 'Can’t tell. Measure it better', 1: 'Still inside the rules', none: 'No verdict here: too little to judge' }[v];
    if (v === 2) {
      const [, q, off] = j.filter(q => q.verdict === 2).map(q => { const r = this.rules[q.row], miss = Math.abs((q.y - q.x) * NS - r.ns); return [miss / r.ns, q, miss]; }).sort((p, q) => q[0] - p[0])[0];
      this.ruled = q;
      say = `Violation: ${this.span(+off.toPrecision(2))} too ${this.rules[q.row].kind === 'min' ? 'short' : 'long'}`;
    } else if (this.sel) this.ruled = j.find(q => !q.verdict && (q.x === this.sel.t || q.y === this.sel.t)) || null;
    $('rref').lastElementChild.textContent = say;
    const d = this.s.decode, dec = $('rdec');
    dec.hidden = !d;
    if (d) dec.lastElementChild.textContent = this.text.some(q => q[3]) ? 'Framing error' : this.read === this.clean ? (d.ascii ? `“${this.word()}”. Nothing wrong` : 'Nothing wrong') : d.ascii ? `Reads “${this.word()}”` : 'Reads other data';
  },
  floodless() { this.ruled = null; delete $('speak').dataset.verdict; $('ruling').hidden = true; },
  word() { return new TextDecoder().decode(new Uint8Array(this.text.map(q => q[4]))).replace(/[\0-\x1f\x7f-\x9f\ufffd]/g, '▯'); },

  // ---- what the visitor can say
  form(given) {
    const f = $('say'), s = this.s; this.typed = '';
    const text = (label, value, max, use) => {
      const i = html('input', { type: 'text', value: (given || value).slice(0, max), maxLength: max, spellcheck: false, id: 'says-in' }), go = first => {
        const v = use(i.value);
        i.setAttribute('aria-invalid', String(!v));
        if (!v) { this.said = ''; $('line').textContent = s.id === 'uart' ? 'Type at least one character.' : `Hex bytes only, for example ${value}. The wires still show the last good line.`; return; }
        this.custom = v; this.typed = i.value === value ? '' : i.value;
        if (!first) { this.stop(); this.fresh = true; this.asked = null; this.patches = []; this.sel = this.pin = null; this.again(true); this.address(); }
      };
      i.oninput = () => go(); if (given) go(true);
      if (given && !this.custom) { i.value = value; i.setAttribute('aria-invalid', 'false'); }
      f.append(html('label', { htmlFor: 'says-in', textContent: label }), i);
    };
    f.replaceChildren(); f.onsubmit = e => e.preventDefault();
    const go = [['run', 1], ['wait', 1040], ['run', 0], ['wait', 640], ['trace'], ['wait', 300]];
    const hex = (v, most) => { if (/[^0-9a-f\s,]/i.test(v)) return null; const b = (v.match(/[0-9a-f]{1,2}/gi) || []).map(x => parseInt(x, 16)).slice(0, most); return b.length ? b : null; };
    if (s.id === 'uart') text('Type something', 'Hi!', 24, v => {
      const b = [...new TextEncoder().encode(v)];
      return b.length ? [...go, ...b.map(x => ['push', x]), ['wait', Math.min(b.length, 5) * 5210 + 1200], ['end']] : null;
    });
    else if (s.id === 'spi') text('Send, in hex', '9F 35 C2', 17, v => {
      const b = hex(v, 6);
      return b && [...go, ...b.flatMap(x => [['push', 0], ['push', x], ['pop']]), ['push', 255], ['wait', 1500], ['end']];
    });
    else if (s.id === 'i2c') text('Write to the EEPROM, in hex', '10 3C', 11, v => {
      const b = hex(v, 4);
      return b && [...go, ['push', 0x53], ...[0xa0, ...b].flatMap(x => [['push', 0x58], ['push', x], ['pop'], ['push', 0x41], ['pop']]), ['push', 0x50], ['pop'], ['wait', 400], ['end']];
    });
    else if (s.id === 'ws2812') {
      const was = (given || '').toLowerCase().split('-').map(c => '#' + c).filter(c => /^#[0-9a-f]{6}$/.test(c));
      const ins = ['#ff3010', '#00a0ff'].map((v, k) => html('input', { type: 'color', value: was[k] || v, ariaLabel: `Colour of LED ${k + 1}` }));
      this.leds = [0, 1].map(() => html('span', { className: 'led' }));
      const send = () => {
        const b = ins.flatMap(i => { const [r, g, bl] = [1, 3, 5].map(k => parseInt(i.value.slice(k, k + 2), 16)); return [g, r, bl]; });
        this.custom = [...go, ['push', 2], ...b.map(x => ['push', x]), ['pop'], ['wait', 300], ['end']];
      };
      ins.forEach(i => { i.oninput = () => { send(); this.typed = ins.map(q => q.value.slice(1)).join('-'); this.stop(); this.asked = null; this.patches = []; this.sel = this.pin = null; this.again(true); this.address(); }; });
      send();
      if (was.length) this.typed = ins.map(q => q.value.slice(1)).join('-');
      f.append(html('label', { textContent: 'Send two colours' }), ...ins, html('label', { textContent: 'The LEDs read' }), ...this.leds);
    } else f.append(html('span', { className: 'note', textContent: `Sends: ${s.sent}` }));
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
        const framed = at(b, Math.round(t + 9.5 * d.bit));  // (an ordinary receiver looks at the middle of the stop bit too)
        out.push([t, t + 10 * d.bit, !framed ? 'framing error' : d.ascii && v > 31 && v < 127 ? `“${String.fromCharCode(v)}”` : hx(v), !framed, v]);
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
        else if (at(b, t - 1) && !at(b, t)) { acc.push(+(t - up > d.split)); if (acc.length === 8) {
          v.push(parseInt(acc.join(''), 2)); acc = [];
          if (v.length % 3 === 1) this.led0 = since;
          if (v.length % 3 === 0) { const [g, r2, bl] = v.slice(-3); out.push([this.led0, t, `LED ${v.length / 3}: red ${hx(r2)}, green ${hx(g)}, blue ${hx(bl)}`]); }
        } }
      }
      if (this.leds) this.leds.forEach((l, k) => { const [g, r2, bl] = v.slice(3 * k, 3 * k + 3); l.style.background = bl === undefined ? '#000' : `rgb(${r2} ${g} ${bl})`; });
    }
    return out;
  },

  // ---- moving about
  t(x) { return this.a + (x - this.gut) / (this.W - this.gut) * (this.z - this.a); },
  x(t) { return this.gut + (t - this.a) / (this.z - this.a) * (this.W - this.gut); },
  view(a, z) {
    if (!this.r) return;
    const w = clamp(z - a, 60, this.r.n);
    this.a = clamp(a, 0, this.r.n - w); this.z = this.a + w;
    this.draw();
  },
  zoom(f, at = !this.r ? 0 : this.sel ? this.sel.t : clamp(this.head, this.a, this.z)) { this.view(at - (at - this.a) * f, at + (this.z - at) * f); },
  pan(d) { this.view(this.a + d, this.z + d); },
  seek(t) { if (!this.r) return; this.head = clamp(t, 0, this.r.n - 1); if (this.head < this.a || this.head > this.z) this.pan(this.head - (this.a + this.z) / 2); this.talk(); this.draw(); },
  go(once) {  // once: only across the stretch in view
    if (!this.r) return;
    this.pin = null;
    if (this.head >= this.r.n - 2 || (this.head >= this.z - 1 && this.z < this.r.n)) this.head = this.head >= this.r.n - 2 ? 0 : this.head;
    if (this.head < this.a || this.head > this.z) this.view(this.head, this.head + this.z - this.a);
    this.playing = true; this.last = 0; $('line').setAttribute('aria-live', 'off');
    $('run').textContent = 'Pause'; $('run').setAttribute('aria-pressed', 'true');
    const step = now => {
      if (!this.playing) return;
      if (this.last) {
        this.head += Math.min(now - this.last, 100) / 7000 * (this.z - this.a);
        if (once && this.head >= this.z) { this.head = this.z; this.stop(); }
        else if (!once && this.head > this.a + (this.z - this.a) * .86 && this.z < this.r.n) { const d = this.head - this.a - (this.z - this.a) * .86; this.a += d; this.z += d; if (this.z > this.r.n) { this.a -= this.z - this.r.n; this.z = this.r.n; } }
        if (this.head >= this.r.n - 1) { this.head = this.r.n - 1; this.stop(); }
      }
      this.last = now; this.talk(true); this.draw();
      if (this.playing) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  },
  stop() { this.playing = false; this.anim = null; if (this.drag === 'auto') this.drag = null; $('line').setAttribute('aria-live', 'polite'); $('run').textContent = 'Play'; $('run').setAttribute('aria-pressed', 'false'); this.talk(); },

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
    if (e.pointerType !== 'touch') return this.begin(e);
    const c = $('scope'), off = () => { c.removeEventListener('pointermove', move); c.removeEventListener('pointerup', tap); c.removeEventListener('pointercancel', off); };
    const at = { offsetX: e.offsetX, offsetY: e.offsetY, clientX: e.clientX, pointerId: e.pointerId, pointerType: 'touch' };
    const move = q => { if (Math.abs(q.clientX - at.clientX) > 7) { off(); this.begin(at); } }, tap = () => { off(); this.begin(at); c.dispatchEvent(new PointerEvent('pointerup', { pointerId: at.pointerId })); };
    c.addEventListener('pointermove', move); c.addEventListener('pointerup', tap); c.addEventListener('pointercancel', off);
  },
  begin(e) {
    if (!this.r) return;
    const c = $('scope'), was = this.patches.map(p => ({ ...p })), x = e.offsetX, y = e.offsetY, h = this.near(x, y);
    if (e.pointerType === 'mouse' && e.button) return;
    try { c.setPointerCapture(e.pointerId); } catch { /* a tap: the finger is gone already */ }
    this.stop(); this.hot = null;
    const sx = e.clientX;
    let moved = false;
    if (h) {
      this.pin = null;
      this.sel = { net: h.net, t: h.t, org: this.origin(h), k: h.k };
      this.drag = q => { if (!moved && Math.abs(q.clientX - sx) < 3) return; moved = true; this.pull(Math.round(this.t(q.clientX - c.getBoundingClientRect().left))); };
    } else {
      const j = this.barAt(x, y);
      if (j) { this.pin = j; this.sel = null; this.head = Math.max(j.x, j.y, j.at); }
      else { this.pin = null; this.seek(this.t(x)); this.drag = q => this.seek(this.t(q.clientX - c.getBoundingClientRect().left)); }
    }
    const move = q => typeof this.drag === 'function' && this.drag(q);
    const up = q => { c.removeEventListener('pointermove', move); c.removeEventListener('pointerup', up); c.removeEventListener('pointercancel', up); this.drag = null; if (h && moved) { if (q.type === 'pointercancel') { this.patches = was; this.sel = null; } this.again(true); this.address(); } this.talk(); this.draw(); };
    c.addEventListener('pointermove', move); c.addEventListener('pointerup', up); c.addEventListener('pointercancel', up);
    this.talk(); this.draw();
  },
  origin(h) {  // where this edge was before anyone touched it
    const p = this.patches.find(q => q.net === h.net.name && q.to === h.t);
    return p ? p.from : h.t;
  },
  pull(to) {
    if (!this.sel || !this.r) return;
    const s = this.sel, org = s.org, bit = 8 + s.net.bit, es = this.edges[s.net.name], k = es.indexOf(s.t);
    if (k < 0) return;
    const lo = k ? es[k - 1] + 3 : 1, hi = k < es.length - 1 ? es[k + 1] - 3 : this.r.n - 2;
    to = clamp(to, lo, hi);
    if (to === s.t) return;
    const level = this.r.pins[s.t] >> bit & 1;
    this.patches = this.patches.filter(p => !(p.net === s.net.name && p.from === org));
    if (to !== org) this.patches.push({ net: s.net.name, from: org, to });
    // the picture follows the hand at once; the chip's answer follows a moment later
    es[k] = to;
    const lvl = to < s.t ? level : 1 - level;
    for (let t = Math.min(to, s.t); t < Math.max(to, s.t); t++) this.r.pins[t] = lvl ? this.r.pins[t] | 1 << bit : this.r.pins[t] & ~(1 << bit);
    s.t = to;
    this.head = this.z;
    if (this.r.n < 120000 || !this.drag) this.again(!this.drag);
    if (!this.drag) this.address();
    this.draw();
  },
  step(d) {
    if (!this.r) return;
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
    if (!this.r || this.trying) return;
    this.stop(); this.pin = null; this.trying = true;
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
    const said = this.custom;
    let h;
    try {
      for (const p of plans.slice(0, 8)) {
        const r = await chip.ask('play', { id, options: { actions: this.custom, patches: [p.wire] } });
        if (this.id !== id || this.custom !== said || this.patches.length) return;
        if (r.stuck || !r.judged.some(j => j.verdict === 2)) continue;
        h ??= p;
        const now = this.r; this.r = r;  // best of all: a fault that an ordinary decoder reads straight over
        const read = this.decode(), same = !read.some(q => q[3]) && read.map(q => q[2]).join(' ') === this.clean;
        this.r = now;
        if (same || !this.s.decode) { h = p; break; }
      }
    } catch (e) { broken(e); return; } finally { this.trying = false; }
    if (this.drag || !this.r) return;
    if (!h) { $('line').innerHTML = 'The chip cannot be sure of a violation here: on this bus its rules are too short for a 60 MHz clock. It can confirm good timing, and it says <b>can’t tell</b> for the rest.'; return; }
    if (h.t < this.a || h.t > this.z) this.pan(h.t - (this.a + this.z) / 2);
    this.sel = { net: h.net, t: h.t, k: h.k, org: h.t };
    const t0 = performance.now(), T = calm.matches ? 0 : 700, from = h.t, me = this.anim = {};
    this.drag = 'auto';  // (anything else the visitor does ends it: see stop)
    const step = now => {
      if (this.anim !== me) return;
      const f = T ? clamp((now - t0) / T, 0, 1) : 1, e = f * f * (3 - 2 * f);
      if (f < 1) { this.pull(Math.round(from + (h.to - from) * e)); requestAnimationFrame(step); } else { this.anim = this.drag = null; this.pull(h.to); this.again(true); this.address(); }
    };
    requestAnimationFrame(step);
  },
  nudge(d) { if (!this.r) return; if (!this.sel) this.step(1); this.stop(); this.pin = null; this.pull(this.sel.t + d * Math.max(2, Math.round((this.z - this.a) / 160))); },

  // ---- saying what happened
  end(rule, which) { return rule[which].replace(/(\S+) (rise|fall|any)/, (_, l, d) => `${this.label(l)} ${d === 'rise' ? 'rising' : d === 'fall' ? 'falling' : 'changing'}`); },
  label(line) { const n = this.s.nets.find(q => q.line === line || q.name === line); return n ? this.s.label[n.name] || n.name : line; },
  span(ns) { return ns < 1000 ? `${num(ns, ns < 10 ? 1 : 0, 0)} ns` : ns < 1e6 ? `${num(ns / 1000, ns < 1e4 ? 3 : ns < 1e5 ? 2 : 1, 0)} µs` : `${num(ns / 1e6, 3, 0)} ms`; },
  limit(q) { return this.span(q.ns); },
  talk(live) {
    const r = this.r; if (!r) return;
    let j = this.pin && r.judged.find(q => q.slot === this.pin.slot && Math.abs(q.y - this.pin.y) < 40), text;
    const sum = [0, 0, 0];
    r.judged.forEach(q => sum[q.verdict]++);
    $('pulls').hidden = !this.sel;
    if (this.sel && !this.pin) {
      const near = r.judged.filter(q => q.x === this.sel.t || q.y === this.sel.t), n = this.sel.net, moved = this.sel.t - this.sel.org;
      const bad = (this.patches.length && this.ruled) || near.find(q => q.verdict === 2) || near.find(q => q.verdict === 0) || near[0];
      text = `${this.label(n.name)} edge${moved ? `, pulled ${this.time(Math.abs(moved))} ${moved < 0 ? 'earlier' : 'later'}` : ` at ${this.time(this.sel.t)}`}. `;
      text += bad ? this.explain(bad) : 'No rule judged this edge.';
      if (sum[2] > 1) text += ` ${sum[2] === 2 ? 'One more interval breaks' : `${sum[2] - 1} more intervals break`} a rule.`;
    } else if (j) text = this.explain(j);
    else {
      let last = null;
      for (const q of r.judged) if (q.at <= this.head) last = q; else break;
      if (live && this.playing) text = last ? this.explain(last) : 'Waiting for the first edge.';
      else {
        const list = [[1, 'pass'], [0, 'can’t tell'], [2, 'violation']].filter(([v]) => sum[v]).map(([v, w]) => `${card(v)}<i>${num(sum[v])} ${v === 2 && sum[v] > 1 ? 'violations' : w}</i>`).join(' &nbsp; ');
        text = `${list}. ` + (sum[2] ? 'The red bars are the intervals that broke a rule. Click any bar for its numbers.' : sum[0] ? 'Yellow is not a fault: that interval is inside the safety margin, or the chip has too little to go on. Click one to see why.' : 'Click a bar for its numbers, or pull an edge.');
      }
    }
    if (r.stuck) text = 'The Player is waiting for something that never came: your change broke the conversation. ' + text;
    if (text !== this.said) { this.said = text; $('line').innerHTML = text; }
    this.follow();
  },
  time(c) { return this.span(c * NS); },
  explain(j) {
    const q = this.rules[j.row], got = j.y - j.x, about = q.doc && !/row \d|gdBit|TSS|FES/.test(q.doc) ? q.doc.replace(/\brun\b/, 'level') : q.plain, more = q.kind === 'min' ? 'least' : 'most';
    const what = `${card(j.verdict)}<i>${about[0].toUpperCase() + about.slice(1)}</i>, from ${this.end(q, 'from')} to ${this.end(q, 'to')}: `, rule = `must be at ${more} ${this.limit(q)}`;
    if (j.flags & 32) return `${what}longer than the chip’s clock can hold; ${rule}. That settles it.`;
    if (j.verdict) return `${what}${this.time(got)}, ${rule}.`;
    const why = j.flags & 16 ? 'an event before it was lost' : j.flags & 8 ? 'two edges came too close together to put in order' : j.flags & 7 ? (j.x < 0 ? 'the first edge came before the Referee was watching' : 'one edge may be a spike') : '';
    if (why) return `${what}${rule}. The chip can’t tell: ${why}.`;
    const [viol, pass] = q.sure, from = q.kind === 'min' ? pass && pass[0] : pass && pass[1];
    return `${what}${this.time(got)}, ${rule}. Inside the margin that this bus needs, with its slow edges${from ? `: only ${q.kind === 'min' ? 'from' : 'up to'} ${this.span(from)} is it certain to pass` : ''}.`;
  },
  follow() {  // the line of each program that runs at the cursor
    const about = this.pin || (!this.playing && this.ruled), t = clamp(Math.floor(about ? about.at : this.head), 0, this.r.n - 1), v = this.r.pcs[t];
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
  lane(i) { const h = this.tall, y = 34 + i * h, m = h > 90 ? 28 : 16; return [y + m, y + h - (h > 60 ? 12 : 7)]; },
  row(i) { return 34 + this.nets.length * this.tall + 14 + i * 25; },
  barAt(x, y) {
    const i = this.rules.findIndex((_, k) => y >= this.row(k) - 2 && y < this.row(k) + 23);
    if (i < 0 || x < this.gut) return null;
    let best = null;
    for (const j of this.r.judged) if (j.row === i) { const a = this.x(Math.max(j.from, this.a - 9)), b = this.x(j.y), d = x < a ? a - x : x > b ? x - b : 0; if (d < 10 && (!best || d < best.d)) best = { d, j }; }
    return best && best.j;
  },
  draw() {
    const c = $('scope'), r = this.r;
    if (!r || !c.clientWidth) return;
    const g = context(c), W = this.W = c.clientWidth, H = c.clientHeight, small = W < 560;
    this.gut = small ? 104 : 232;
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
      const bad = j.verdict === 2, y = this.row(j.row), x0 = this.x(Math.max(j.from, this.a - 20)), x1 = this.x(j.y) + (bad ? Math.max(0, (20 - (this.x(j.y) - x0)) / 2) : 0), ww = Math.max(x1 - x0, bad ? 20 : 2.5);
      g.fillStyle = COLOR[j.verdict]; g.fillRect(x1 - ww, y + (bad ? -1 : 2), ww, bad ? 23 : 17);
      if (bad) { g.strokeStyle = INK; g.lineWidth = 2; g.strokeRect(x1 - ww, y - 1, ww, 23); }
      if (this.pin && this.pin.slot === j.slot && Math.abs(this.pin.y - j.y) < 40) { g.strokeStyle = INK; g.lineWidth = 2; g.strokeRect(x1 - ww, y + 2, ww, 17); }
      if (ww > 15) signs.push([j.verdict, x1 - 10, y + 10.5]);
      const wide = this.time(j.y - j.x);
      if (ww > 88 && j.x >= 0 && j.from === j.x && !(j.flags & 32)) { g.fillStyle = INK; g.font = '600 13px Archivo'; g.fillText(wide, Math.max(x0, this.gut) + 6, y + 15); }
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
    this.names(g);
    this.drawMap();
  },
  names(g) {
    const small = this.W < 560;
    this.gut = small ? 104 : 232;
    this.nets.forEach((n, i) => { const [top, bot] = this.lane(i); g.font = '660 16px Archivo'; g.fillStyle = INK; g.fillText(this.s.label[n.name] || n.name, small ? 10 : 24, (top + bot) / 2 + 6); });
    this.rules.forEach((q, i) => {
      const y = this.row(i) + 15;
      g.font = `560 ${small ? 12.5 : 14}px Archivo`; g.fillStyle = INK; g.fillText(q.plain, small ? 10 : 24, y);
      if (!small) { g.textAlign = 'right'; g.fillStyle = SOFT; g.font = '460 14px Archivo'; g.fillText(`${q.kind === 'min' ? '≥' : '≤'} ${this.limit(q)}`, this.gut - 14, y); g.textAlign = 'left'; }
    });
  },
  // Everything of this run for a waveform viewer: the wires, and each rule's verdict (0 none, 1 pass, 2 violation, 3 can't tell)
  save() {
    if (!this.r) return;
    const r = this.r, id = k => String.fromCharCode(33 + k), nets = this.s.nets, rules = this.rules, out = ['$comment Referee demo: ' + this.s.name + ', the chip in the browser. 1 step = 1 clock at 60 MHz (16.667 ns) $end', '$timescale 1ns $end', '$scope module referee $end'];
    nets.forEach((n, k) => out.push(`$var wire 1 ${id(k)} ${(this.s.label[n.name] || n.name).replace(/\W/g, '_')} $end`));
    rules.forEach((q, k) => out.push(`$var wire 2 ${id(nets.length + k)} verdict_${q.name} $end`));
    out.push('$upscope $end', '$enddefinitions $end');
    const at = new Map(), put = (t, v) => at.has(t) ? at.get(t).push(v) : at.set(t, [v]);
    nets.forEach((n, k) => { let was = -1; for (let t = 0; t < r.n; t++) { const lv = r.pins[t] >> 8 + n.bit & 1; if (lv !== was) put(t, lv + id(k)); was = lv; } });
    rules.forEach((_, k) => put(0, 'b0 ' + id(nets.length + k)));
    r.judged.forEach(j => { put(j.at, `b${[11, '01', 10][j.verdict]} ${id(nets.length + j.row)}`); put(j.at + 2, `b0 ${id(nets.length + j.row)}`); });
    [...at.keys()].sort((p, q) => p - q).forEach(t => out.push('#' + Math.round(t * NS), ...at.get(t)));
    const a = html('a', { href: URL.createObjectURL(new Blob([out.join('\n') + '\n'], { type: 'text/plain' })), download: `referee-${this.id}.vcd` });
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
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
    this.img = new Image(); this.img.src = 'data:image/webp;base64,' + $('x-dieimg').textContent; await this.img.decode();
    const count = d.blocks.map((_, i) => [...d.block].filter(c => +c === i).length);
    d.blocks.forEach((b, i) => {
      const e = html('button', { textContent: this.names[b][0], title: `${count[i]} flip-flops: ${this.names[b][1]}` });
      e.setAttribute('aria-pressed', 'false');
      e.onclick = () => this.pick(this.only === i ? -1 : i);
      $('blocks').append(e);
    });
    this.count = count;
    // the middle of each part, for its name: the densest spot, not the average of two far islands
    this.mid = d.blocks.map((_, i) => {
      const at = [...d.block].map((c, k) => +c === i ? k : -1).filter(k => k >= 0), cell = new Map();
      for (const k of at) { const q = Math.floor(d.x[k] / 180) + ',' + Math.floor(d.y[k] / 120); cell.set(q, [...(cell.get(q) || []), k]); }
      const best = [...cell.values()].sort((p, q) => q.length - p.length)[0];
      return [best.reduce((v, k) => v + d.x[k], 0) / best.length, best.reduce((v, k) => v + d.y[k], 0) / best.length];
    });
    $('layout').addEventListener('click', e => {
      const c = $('layout'), up = c.clientHeight > c.clientWidth, k = up ? c.clientHeight / d.die[0] : c.clientWidth / d.die[0];
      const x = up ? e.offsetY / k : e.offsetX / k, y = up ? e.offsetX / k : (c.clientHeight - e.offsetY) / k;
      let best = 1e9, i = -1;
      for (let q = 0; q < d.x.length; q++) { const w = Math.hypot(d.x[q] - x, d.y[q] - y); if (w < best) { best = w; i = +d.block[q]; } }
      this.pick(best < 60 && i !== this.only ? i : -1);
    });
    $('drun').onclick = () => this.playing ? this.stop() : this.go();
    addEventListener('resize', () => this.draw());
    new IntersectionObserver(es => { this.there = es[0].isIntersecting; if (this.there && !this.began && !calm.matches) { this.began = true; this.go(); } if (!this.there) this.stop(); }, { threshold: .35 }).observe($('layout'));
    this.d = d;  // (from here on there is something to draw)
    this.draw();
  },
  pick(i) { this.only = i; [...$('blocks').children].forEach((q, k) => q.setAttribute('aria-pressed', String(k === i))); this.draw(); },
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
      if (last) this.head += Math.min(now - last, 100) / 1000 * this.rate;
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
    // on a phone the die stands on its side: along the long edge there is room for it
    const g = context(c), W = c.clientWidth, H = c.clientHeight, up = H > W, k = up ? H / d.die[0] : W / d.die[0], small = Math.max(W, H) < 900;
    const box = (x, y, w, h) => up ? [y * k, x * k, h * k, w * k] : [x * k, H - (y + h) * k, w * k, h * k];  // microns, y up -> pixels
    const r = this.r, t = Math.floor(this.head);
    g.save();
    if (up) { g.translate(W, 0); g.rotate(Math.PI / 2); }
    g.globalAlpha = this.only < 0 ? .5 : .34; g.globalCompositeOperation = 'lighter'; g.drawImage(this.img, 0, 0, up ? H : W, up ? W : H);
    g.restore();
    const label = (text, x, y, size, color = '#fff') => { g.font = `${size > 13 ? 640 : 600} ${size}px Archivo`; g.lineWidth = 4; g.lineJoin = 'round'; g.strokeStyle = '#000'; g.strokeText(text, x, y); g.fillStyle = color; g.fillText(text, x, y); };
    // the two program memories, and the instruction each is handing out right now
    for (const e of ['referee', 'player']) {
      const [px, py, w, h] = box(...d.sram[e], 236.8, 191.34);
      g.strokeStyle = 'rgb(255 255 255 / 55%)'; g.lineWidth = 1; g.strokeRect(px + .5, py + .5, w - 1, h - 1);
      const own = e === 'referee' ? 'Referee’s' : 'Player’s', thin = w < 140;
      label(thin ? own : own + ' program', px + 9, py + (small ? 18 : 24), small ? 12 : 15);
      if (thin) label('program', px + 9, py + 33, 12);
      if (!r || small) continue;
      const n = e === 'referee' ? 0 : 1, pc = r.pcs[t] >>> 16 * n & 0x7fff, ln = this.s.lines[n][pc], txt = this.s.text[n];
      g.save(); g.beginPath(); g.rect(px, py, w - 6, h); g.clip();
      for (let q = -1; q <= 1; q++) { g.fillStyle = q ? '#9a9fa6' : '#fff'; g.font = '400 11.5px "Martian Mono"'; g.fillText((txt[ln - 1 + q] || '').split(';')[0].replace(/\s+/g, ' ').trim(), px + 10, py + h - 52 + (q + 1) * 18); }
      g.restore();
    }
    const cw = 12.5, ch = 3.78, mark = (i, grow) => { const [x, y, w, h] = box(d.x[i], d.y[i], cw, ch), gw = Math.max(0, (up ? 2.4 : 4) - w) / 2, gh = Math.max(0, (up ? 4 : 2.6) - h) / 2; g.fillRect(x - grow - gw, y - grow - gh, w + 2 * (grow + gw), h + 2 * (grow + gh)); };
    g.fillStyle = this.only < 0 ? 'rgb(255 255 255 / 15%)' : 'rgb(255 255 255 / 45%)';
    for (let i = 0; i < d.x.length; i++) if (this.only < 0 || +d.block[i] === this.only) mark(i, 0);
    let v = null;
    if (r) {
      const back = Math.round(clamp(this.rate * .4, 40, 400)), glow = new Map();
      for (let q = Math.max(0, t - back); q <= t && q < r.offsets.length - 1; q++) for (let o = r.offsets[q]; o < r.offsets[q + 1]; o++) glow.set(r.toggles[o], q);
      for (const j of r.judged) if (j.at <= t && j.at > t - this.rate * .55) v = j;
      for (const [i, q] of glow) {
        const b = d.blocks[+d.block[i]];
        if (this.only >= 0 && +d.block[i] !== this.only) continue;
        const age = (t - q) / back, hot = v && q >= v.at - 1 && (b === 'verdict' || b === 'counters');
        g.globalAlpha = (1 - age) ** 1.6;
        g.fillStyle = hot ? COLOR[v.verdict] : '#fff';
        mark(i, hot ? 3 : 1.2 * (1 - age));
      }
      g.globalAlpha = 1;
    }
    // names on the silicon; the verdict block says what it has just decided
    d.blocks.forEach((b, i) => {
      if (this.only >= 0 ? i !== this.only : small && !['verdict', 'player', 'counters', 'edges'].includes(b)) return;
      const [x, y] = box(...this.mid[i], 0, 0), said = v && b === 'verdict', size = said ? (small ? 17 : 24) : small ? 12.5 : 15, text = said ? WORD[v.verdict] : this.names[b][0];
      g.font = `640 ${size}px Archivo`;
      const w = g.measureText(text).width, lx = clamp(x - w / 2, 8, W - w - 8), ly = clamp(y, 24, H - 10);
      if (said) { g.fillStyle = COLOR[v.verdict]; g.fillRect(lx - 9, ly - size + 1, w + 18, size + 9); g.fillStyle = INK; g.fillText(text, lx, ly + 2); } else label(text, lx, ly, size);
    });
    if (!r) return;
    $('dclock').textContent = this.only >= 0 ? `${this.count[this.only]} one-bit memories: ${this.names[d.blocks[this.only]][1]}` : `${this.s.name}, ${stage.time(t)}. Slowed down ${num(Math.round(60e3 / this.rate))},000 times.`;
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

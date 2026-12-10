# SPDX-License-Identifier: Apache-2.0
"""Analog strict checker for the stateless I2C referee: the fifth independent review's checker
(18 Nov, scratchpad review5/indep.py), brought into the repository as a regression harness, with
the definitions of 18 Nov evening (the 300 ns window: rules 10 / 11; tSP; see truth()).

Own generator (continuous time, ns), own analog edge model (RC / linear segments from the actual
voltage, so runts and interrupted edges are real), own spec-edge extraction (30% / 70% with
hysteresis), own Schmitt pad model + per-edge delay + clock ppm, own truth classification (UM10204
Fast-mode + our window definition, ISA-V1-DIFF 2.R), own verdict -> edge mapping. Only the model,
the assembler and the firmware come from the spike. Not a test file itself: test_ref_i2c_analog.py
runs the review's directed cases and a small fuzz; `python3 spike/tests/analog_i2c.py N` the big one.
"""
import math, random, sys, contextlib, io, re, os  # noqa: E401
from collections import Counter
from pathlib import Path

WT = str(Path(__file__).resolve().parent.parent)
sys.path.insert(0, WT)
import asm_v1  # noqa
import model_v1  # noqa
from model_v1 import M16  # noqa

CLK = 60e6
CYC = 1e9 / CLK  # ns per cycle
SDA, SCL = 0, 1
SRC = open(WT + "/firmware/i2c_fm_referee.s").read()


def fast_src(src):
    out = src.replace(".bus  ppm 100, skew 5ns, vil 0.242, vih 0.606", ".bus  ppm 100, skew 2ns, vil 0.242, vih 0.606")
    assert out != src
    out = out.replace(".line SDA, 0, rise rc 2200 100e-12, fall scope 20ns", ".line SDA, 0, rise scope 10ns, fall scope 10ns")
    out = out.replace(".line SCL, 1, rise rc 2200 100e-12, fall scope 20ns", ".line SCL, 1, rise scope 10ns, fall scope 10ns")
    assert out.count("scope 10ns") == 4
    return out


def slowfall_src(src):
    out = src.replace(".line SCL, 1, rise rc 2200 100e-12, fall scope 20ns", ".line SCL, 1, rise rc 2200 100e-12, fall scope 250ns")
    assert out != src
    return out


# bus kinds: declared transition times (30-70 ns), shapes allowed, skew ns
BUSES = {
    "slow": dict(src=SRC, rise={SDA: 186.406, SCL: 186.406}, fall={SDA: 20.0, SCL: 20.0},
                 rshape=("exp",), fshape=("lin", "exp"), skew=5.0),
    "fast": dict(src=fast_src(SRC), rise={SDA: 10.0, SCL: 10.0}, fall={SDA: 10.0, SCL: 10.0},
                 rshape=("lin", "exp"), fshape=("lin", "exp"), skew=2.0),
    "slowfall": dict(src=slowfall_src(SRC), rise={SDA: 186.406, SCL: 186.406}, fall={SDA: 20.0, SCL: 250.0},
                     rshape=("exp",), fshape=("lin", "exp"), skew=5.0),
}
# rule -> (bound ns, is_max)
N_NS = {0: 100, 1: 0, 3: 1300, 4: 600, 5: 600, 6: 600, 7: 600, 8: 1300, 10: 0, 11: 0}
RULES = {0: "tSU;DAT", 1: "tHD;DAT", 3: "tLOW", 4: "tHIGH", 5: "tHD;STA", 6: "tSU;STA", 7: "tSU;STO", 8: "tBUF",
         10: "tHD;STA|tHD;DAT", 11: "STOP|tHD;DAT"}
CANT_TELL_ONLY = {11}


def rule_matches(entry_rule, b, v):
    """as test_ref_i2c.rule_matches: rule 11 only as CAN'T TELL; a window pair may be answered
    CAN'T TELL as a tHD;DAT (bound 1) when the pads saw the window edge after SCL's fall."""
    if entry_rule == b:
        return entry_rule not in CANT_TELL_ONLY or v == "INDET"
    return v == "INDET" and ((b == 1 and entry_rule in (10, 11))
            or (b == 10 and entry_rule == 1))

RX_NS = 300.0
SCHMITT = True
TSP = float(os.environ.get("TSP", "50"))  # UM10204 Fast-mode: spikes narrower than 50 ns are suppressed by receivers


# ------------------------------------------------------------------ analog model
class Line:
    """drive changes [(t, level)] -> piecewise voltage. rise/fall: dict(T=30-70 time ns, shape)."""

    def __init__(self, drives, rise, fall):
        self.segs = []  # (t0, t1, v0, target, shape, rate) ; v(t) on [t0, t1)
        v, t_prev, tgt_prev = 1.0, -1e18, 1.0
        self.rise, self.fall = rise, fall
        drives = sorted(drives)
        for i, (t, lv) in enumerate(drives):
            # voltage at t from the previous segment
            if self.segs:
                v = self.v_at_seg(self.segs[-1], t)
                s = self.segs[-1]
                self.segs[-1] = (s[0], t, s[2], s[3], s[4], s[5])
            p = rise if lv else fall
            self.segs.append((t, 1e18, v, float(lv), p["shape"], p["T"]))

    @staticmethod
    def v_at_seg(s, t):
        t0, t1, v0, tgt, shape, T = s
        dt = t - t0
        if dt <= 0:
            return v0
        if T <= 0:
            return tgt
        if shape == "exp":
            tau = T / math.log(7 / 3)
            return tgt + (v0 - tgt) * math.exp(-dt / tau)
        slope = 0.4 / T
        if tgt > v0:
            return min(tgt, v0 + slope * dt)
        return max(tgt, v0 - slope * dt)

    @staticmethod
    def cross_seg(s, L):
        """time the segment crosses level L (strictly moving toward target), or None."""
        t0, t1, v0, tgt, shape, T = s
        if not ((v0 < L <= tgt) or (tgt <= L < v0)):
            return None
        if T <= 0:
            t = t0
        elif shape == "exp":
            tau = T / math.log(7 / 3)
            t = t0 + tau * math.log((v0 - tgt) / (L - tgt)) if L != tgt else 1e18
        else:
            t = t0 + abs(L - v0) / (0.4 / T)
        return t if t < t1 else None


def spec_edges(line):
    """complete spec edges with hysteresis 0.3 / 0.7: [(dir 1 rise/0 fall, first, last, seg_first, seg_last)]."""
    out, state = [], 1
    cand = None  # (time, seg) of the latest crossing of the 'first' level in the current direction
    for k, s in enumerate(line.segs):
        rising = s[3] > s[2]
        if state == 1:
            # looking for a fall: first = 0.7 down, last = 0.3 down
            if not rising:
                t7 = Line.cross_seg(s, 0.7)
                if t7 is not None or (s[2] <= 0.7 and cand is None):
                    if t7 is not None:
                        cand = (t7, k)
                t3 = Line.cross_seg(s, 0.3)
                if t3 is not None:
                    if cand is None:
                        cand = (s[0], k)
                    out.append((0, cand[0], t3, cand[1], k))
                    state, cand = 0, None
            else:
                # rising again while high: a later fall's 'first' is a new 0.7 crossing
                if Line.cross_seg(s, 0.7) is not None:
                    cand = None
        else:
            if rising:
                t3 = Line.cross_seg(s, 0.3)
                if t3 is not None:
                    cand = (t3, k)
                t7 = Line.cross_seg(s, 0.7)
                if t7 is not None:
                    if cand is None:
                        cand = (s[0], k)
                    out.append((1, cand[0], t7, cand[1], k))
                    state, cand = 1, None
            else:
                if Line.cross_seg(s, 0.3) is not None:
                    cand = None
    return out


SPIKE_ORDER = os.environ.get("SPIKE_ORDER", "shortest")  # "shortest" (our definition, ISA-V1-DIFF 2.F) or "first"


def spike_filter(es):
    """UM10204 tSP: a level narrower than TSP (from one edge's last crossing to the next one's first)
    is a spike: drop both edges, repeatedly. OUR DEFINITION (ISA-V1-DIFF 2.F): the SHORTEST such level
    first, and among equally short ones the EARLIEST (review 7 N3: min over (length, index)); the fifth
    review's checker took the first one found: SPIKE_ORDER=first."""
    es = list(es)
    while True:
        cand = [(es[i + 1][1] - es[i][2], i) for i in range(len(es) - 1) if es[i + 1][1] - es[i][2] < TSP]
        if not cand:
            return es
        i = min(cand)[1] if SPIKE_ORDER == "shortest" else cand[0][1]
        del es[i:i + 2]


def pad_events(line, vt_r, vt_f, d_r, d_f):
    """Schmitt-style pad: [(time incl. delay, dir, seg)]."""
    out, state = [], 1
    for k, s in enumerate(line.segs):
        if state == 1 and s[3] < s[2]:
            t = Line.cross_seg(s, vt_f)
            if t is not None:
                out.append((t + d_f, 0, k))
                state = 0
        elif state == 0 and s[3] > s[2]:
            t = Line.cross_seg(s, vt_r)
            if t is not None:
                out.append((t + d_r, 1, k))
                state = 1
    # monotone per line
    fixed, last = [], -1e18
    for t, d, k in out:
        t = max(t, last + 1e-3)
        fixed.append((t, d, k))
        last = t
    return fixed


# ------------------------------------------------------------------ truth (UM10204 + option A, my reading)
def truth(edges):
    """edges: {line: [(dir, first, last, ...)]} -> set of (rule, (line, idx), (line, idx)) and dict -> spec interval ns."""
    ev = sorted([(e[1], ln, i, e) for ln in (SDA, SCL) for i, e in enumerate(edges[ln])])
    scl_falls = [e[1] for e in edges[SCL] if e[0] == 0]
    out = {}
    scl_hi = True
    last_rise = last_fall = None  # (id, edge)
    sda_last = None
    start_pending = None
    stop_since_rise = None
    early = []
    fi = 0

    def add(rule, a, b, spec):
        out[(rule, a[0], b[0])] = spec

    for t, ln, i, e in ev:
        me = ((ln, i), e)
        if ln == SCL:
            if e[0] == 1:
                if last_fall is not None:
                    add(3, last_fall, me, e[1] - last_fall[1][2])
                if sda_last is not None:
                    add(0, sda_last, me, e[1] - sda_last[1][2])
                last_rise, scl_hi, stop_since_rise = me, True, None
            else:
                for x in early:  # the 300 ns window (ISA-V1-DIFF 2.R): an SDA fall -> rule 10, a rise -> 11
                    add(10 if x[1][0] == 0 else 11, me, x, x[1][1] - e[1])  # from SCL's first crossing
                early = []
                if start_pending is not None:
                    add(5, start_pending, me, e[1] - start_pending[1][2])
                    start_pending = None
                elif last_rise is not None:
                    add(4, last_rise, me, e[1] - last_rise[1][2])
                last_fall, scl_hi = me, False
        else:
            if not scl_hi:
                if last_fall is not None:
                    add(1, last_fall, me, e[1] - last_fall[1][2])
            else:
                nf = next((f for f in scl_falls if f > t), None)
                if nf is not None and nf - t < RX_NS:
                    early.append(me)
                elif e[0] == 0:  # START
                    if stop_since_rise is not None:
                        add(8, stop_since_rise, me, e[1] - stop_since_rise[1][2])
                    elif last_rise is not None:
                        add(6, last_rise, me, e[1] - last_rise[1][2])
                    start_pending = me
                else:  # STOP
                    if last_rise is not None:
                        add(7, last_rise, me, e[1] - last_rise[1][2])
                    stop_since_rise, start_pending = me, None
            sda_last = me
    return out


# ------------------------------------------------------------------ model run
IDLE = 300


class Rec(model_v1.Model):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.jlog = []

    def _judge(self, f):
        super()._judge(f)
        self.j_pend["rec"] = dict(b=f["b"], X=self._abs_tag(self.tag["X"]), Y=self._abs_tag(self.tag["Y"]), absn=self.abs_now, now=self.now,
                                  pc=self.pc)

    def _abs_tag(self, tag):
        """(ch, edge, value) -> (ch, edge, value) with value replaced by the edge's unwrapped cycle
        (abs_now scale, minus the offset below), found in the model's edge history: an old (M)
        timestamp's 16-bit value aliases on waves longer than 65,536 cycles."""
        t = tag[3]
        if t is None:
            return None
        ch, edge, val = t
        hit = [c for c, e in self.levels[ch] if e == edge and (c & M16) == val]
        return (ch, edge, ("abs", hit[-1]) if hit else val)

    def _judge2(self, jp):
        n = len(self.fifo_v)
        r = super()._judge2(jp)
        if len(self.fifo_v) > n:
            rec = jp["rec"]
            rec["hdr"] = self.fifo_v[n]
            self.jlog.append(rec)
        return r


_ASM = {}
STRICT_INFO = {}


WORDS = asm_v1.PROGRAM_WORDS  # the Referee engine (v1.0: 128 words)


def assemble(src):
    if src not in _ASM:
        a = asm_v1.Assembler(CLK, WORDS)
        with contextlib.redirect_stdout(io.StringIO()):
            words = a.assemble(src)
        _ASM[src] = (a, words, a.image(words))
    return _ASM[src]


def run_model(src, psda, pscl, depth, model=Rec):
    a, words, img = assemble(src)
    md = model(words=WORDS, depth=depth)
    g = asm_v1.global_image({})
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    idle_in = (1 << 4) | (1 << 5)
    for _ in range(IDLE):
        md.step(idle_in, 0)
    assert md.state == "running"
    for s, c in zip(psda, pscl):
        md.step((s << 4) | (c << 5), 0)
        md.verdict_pop()
    for _ in range(300):
        md.step((psda[-1] << 4) | (pscl[-1] << 5), 0)
        md.verdict_pop()
    return a, md


def calib():
    md = Rec(words=WORDS)
    md.run()
    for _ in range(IDLE):
        md.step(0, 0)
    for _ in range(10):
        md.step(1 << 5, 0)
    t = [t for t, e in md.levels[SCL] if e == 0][-1]
    return t - IDLE


LAT = calib()


# ------------------------------------------------------------------ generator (ns)
def mix(rng, choices):
    r = rng.random()
    acc = 0
    for p, f in choices:
        acc += p
        if r < acc:
            return f()
    return choices[-1][1]()


def gen(rng, n_transfers, adv=1.0, legal=False, long_idle=False):
    """-> drives {SDA: [(t, lv)], SCL: [...]} in ns. adv: weight of adversarial draws."""
    d = {SDA: [], SCL: []}
    lv = {SDA: 1, SCL: 1}
    t = 3000.0

    def set_(ln, v, at):
        if lv[ln] != v:
            d[ln].append((at, v))
            lv[ln] = v

    def iv(nmin, near300=False):
        if legal:
            return nmin * rng.uniform(1.05, 1.6) + 30
        ch = [(0.45, lambda: nmin * rng.uniform(1.0, 1.6) + 20),
              (0.2 * adv, lambda: nmin * rng.uniform(0.0, 1.0)),
              (0.15 * adv, lambda: nmin + rng.uniform(-60, 60)),
              (0.1 * adv, lambda: rng.uniform(5, 80))]
        if near300:
            ch.append((0.25 * adv, lambda: rng.uniform(200, 420)))
        return max(3.0, mix(rng, ch))

    for tr in range(n_transfers):
        if long_idle and rng.random() < 0.5:
            t += rng.uniform(274e3, 290e3)
        # START
        set_(SDA, 0, t)
        t += iv(600, near300=True)
        nbits = 9 * rng.randrange(1, 3)
        ends = ["stop"] if rng.random() < 0.6 else ["restart", "stop"]
        for seg, end in enumerate(ends):
            for b in [rng.randrange(2) for _ in range(nbits if seg == 0 else 9)] + [end]:
                tf = t
                set_(SCL, 0, tf)
                low = iv(1300)
                want = {"stop": 0, "restart": 1}.get(b, b)
                if legal:
                    hd = rng.uniform(0, min(800, low - 150))
                else:
                    hd = mix(rng, [(0.5, lambda: rng.uniform(0, 900)),
                                   (0.2 * adv, lambda: rng.uniform(-40, 40)),
                                   (0.2 * adv, lambda: rng.uniform(-420, -150)),  # data change while SCL high, before its fall
                                   (0.1 * adv, lambda: low + rng.uniform(-60, 60))])  # near / after SCL rise
                if hd < 0:
                    # the data change comes before SCL's fall (SCL high): move SCL's fall later
                    set_(SCL, 1, tf)  # undo: SCL still high
                    d[SCL] = [x for x in d[SCL] if not (x[0] == tf and x[1] == 0)]
                    lv[SCL] = 1
                    set_(SDA, want, tf)
                    tf2 = tf - hd
                    set_(SCL, 0, tf2)
                    t = tf2 + low
                else:
                    t_ch = tf + hd
                    t = tf + low
                    if t_ch < t:
                        set_(SDA, want, t_ch)
                        set_(SCL, 1, t)
                    else:
                        set_(SCL, 1, t)
                        set_(SDA, want, t_ch)
                        t = max(t, t_ch)
                if lv[SCL] == 0:
                    set_(SCL, 1, t)
                if b == "stop":
                    t += iv(600, near300=True)
                    set_(SDA, 1, t)
                    if not legal and rng.random() < 0.15 * adv:  # SCL pulse(s) between STOP and START
                        t += rng.uniform(20, 900)
                        set_(SCL, 0, t)
                        t += rng.uniform(20, 900)
                        set_(SCL, 1, t)
                    t += min(iv(1300), 200000)
                elif b == "restart":
                    t += iv(600, near300=True)
                    set_(SDA, 0, t)
                    t += iv(600, near300=True)
                else:
                    t += iv(600, near300=True)
    t += 3000
    return d, t


def add_glitches(rng, d, n, wmin=5.0, wmax=120.0):
    """short full drive pulses, mostly near an edge of the other line."""
    d = {k: list(v) for k, v in d.items()}
    allev = [(ln, t) for ln in (SDA, SCL) for t, _ in d[ln]]
    for _ in range(n):
        if allev and rng.random() < 0.7:
            ln0, t0 = rng.choice(allev)
            ln = 1 - ln0
            tc = t0 + rng.uniform(-80, 80)
        else:
            ln = rng.randrange(2)
            tmax = max(t for _, t in allev) if allev else 1e4
            tc = rng.uniform(3000, tmax)
        w = rng.uniform(wmin, wmax)
        # level of the line at tc
        lvl = 1
        for t, v in sorted(d[ln]):
            if t <= tc:
                lvl = v
        nxt = [t for t, _ in d[ln] if t > tc]
        if nxt and min(nxt) - tc < w + 1:
            w = (min(nxt) - tc) * 0.5
        if w < 1:
            continue
        d[ln] += [(tc, 1 - lvl), (tc + w, lvl)]
    for ln in d:
        d[ln].sort()
    return d


def add_runts(rng, d, n, wmin=20.0, wmax=400.0, gap=500.0):
    """review 7 / the 19 Nov runt fuzz: n driver pulses of wmin..wmax ns on random lines, at least `gap`
    ns away from that line's own drive changes (so they are single pulses inside a level: depending on
    the width and the edge times, a single-turn runt, a complete pulse, or nothing at the pads)."""
    d = {k: list(v) for k, v in d.items()}
    tmax = max(t for ln in d for t, _ in d[ln]) if any(d.values()) else 1e4
    for _ in range(n):
        ln = rng.randrange(2)
        for _try in range(20):
            tc = rng.uniform(3000, tmax)
            w = rng.uniform(wmin, wmax)
            if all(abs(t - tc) > gap and abs(t - tc - w) > gap for t, _ in d[ln]):
                lvl = 1
                for t, v in sorted(d[ln]):
                    if t <= tc:
                        lvl = v
                d[ln] += [(tc, 1 - lvl), (tc + w, lvl)]
                d[ln].sort()
                break
    return d


# ------------------------------------------------------------------ one strict run
def random_phys(rng, bus):
    B = BUSES[bus]
    vil, vih = 0.242, 0.606
    P = {}
    for ln in (SDA, SCL):
        for dr, T0, shapes in ((1, B["rise"][ln], B["rshape"]), (0, B["fall"][ln], B["fshape"])):
            T = T0 * rng.choice([1.0, rng.uniform(0.6, 1.0), rng.random(), 1e-3])
            P[(ln, dr)] = dict(T=T, shape=rng.choice(shapes),
                               vt=rng.choice([vil, vih, rng.uniform(vil, vih)]),
                               dl=rng.choice([0.0, B["skew"], rng.uniform(0, B["skew"])]))
    for ln in (SDA, SCL):
        a, b = P[(ln, 1)]["vt"], P[(ln, 0)]["vt"]
        if SCHMITT and b > a:
            P[(ln, 1)]["vt"], P[(ln, 0)]["vt"] = b, a
    eps = rng.uniform(-100e-6, 100e-6)
    return P, eps


def build(drives, t_end, P, eps):
    lines = {ln: Line(drives[ln], P[(ln, 1)], P[(ln, 0)]) for ln in (SDA, SCL)}
    edges = {ln: spike_filter(spec_edges(lines[ln])) for ln in (SDA, SCL)}
    pads = {ln: pad_events(lines[ln], P[(ln, 1)]["vt"], P[(ln, 0)]["vt"], P[(ln, 1)]["dl"], P[(ln, 0)]["dl"])
            for ln in (SDA, SCL)}
    per = CYC * (1 + eps)
    n = int(t_end / per) + 2
    waves, padidx = {}, {}
    for ln in (SDA, SCL):
        w = [1] * n
        idx = {}
        lvl, j = 1, 0
        ev = pads[ln]
        for k in range(n):
            tk = k * per
            while j < len(ev) and ev[j][0] <= tk:
                lvl = ev[j][1]
                if w[k - 1] != lvl if k else False:
                    pass
                j += 1
            w[k] = lvl
        # pad edge per wave index: the LAST pad event of the matching dir up to that sample
        j = 0
        for k in range(1, n):
            if w[k] != w[k - 1]:
                # which pad event caused it: last event with time <= k*per of dir w[k]
                cand = [e for e in ev if e[0] <= k * per and e[1] == w[k]]
                idx[k] = cand[-1] if cand else None
        waves[ln], padidx[ln] = w, idx
    # pad event -> spec edge (by segment)
    seg2edge = {}
    for ln in (SDA, SCL):
        for i, e in enumerate(edges[ln]):
            for sg in range(e[3], e[4] + 1):
                seg2edge[(ln, e[0], sg)] = i
    return lines, edges, pads, waves, padidx, seg2edge


def complete(lines):
    """every transition monotonic and through the whole range 0.242 .. 0.7 before the next one."""
    for ln in lines.values():
        for s in ln.segs[:-1]:
            t0, t1, v0, tgt, shape, T = s
            v1 = Line.v_at_seg(s, t1)
            if tgt > v0 and not (v0 <= 0.242 and v1 >= 0.7):
                return False
            if tgt < v0 and not (v0 >= 0.7 and v1 <= 0.242):
                return False
    return True


def strict(bus, drives, t_end, P, eps, depth, model=Rec, src=None):
    lines, edges, pads, waves, padidx, seg2edge = build(drives, t_end, P, eps)
    STRICT_INFO["complete"] = complete(lines)
    STRICT_INFO["envelope"] = envelope_class(lines, P, pads)
    tru = truth(edges)
    src = src or BUSES[bus]["src"]
    a, md = run_model(src, waves[SDA], waves[SCL], depth, model=model)
    probs, claims = [], Counter()
    for rec in md.jlog:
        b, hdr = rec["b"], rec["hdr"]
        v = ["INDET", "PASS", "VIOL", "?"][hdr >> 14]
        poisoned, flagged = hdr >> 10 & 1, bool(hdr & 0x3808)
        if poisoned:
            if v != "INDET":
                probs.append(("POISONED CLAIM", b, v))
            continue
        if flagged and v == "INDET":
            continue
        claims[v] += 1
        ids = []
        for tag in (rec["X"], rec["Y"]):
            if tag is None:
                ids.append(None)
                continue
            ch, edge, val = tag
            k = val[1] - IDLE - LAT if isinstance(val, tuple) else rec["absn"] - ((rec["now"] - val) & M16) - IDLE - LAT
            pe = padidx.get(ch, {}).get(k)
            if pe is None:
                ids.append(("nopad", ch, k))
                continue
            dr = 1 if edge == 0 else 0
            if pe[1] != dr:
                ids.append(("dir", ch, k))
                continue
            i = seg2edge.get((ch, dr, pe[2]))
            ids.append((ch, i) if i is not None else ("runt", ch, k))
        if b not in RULES:
            probs.append(("BOUND NOT A RULE", b, v))
            continue
        key = next(((r, ids[0], ids[1]) for r in RULES if (r, ids[0], ids[1]) in tru and rule_matches(r, b, v)), None)
        if key is None:
            probs.append(("WRONG PAIR", RULES[b], v, ids, rec["absn"] - IDLE - LAT, rec["pc"]))
            continue
        spec = tru[key]
        if v != "INDET":
            ok = spec >= N_NS[key[0]]
            if ok != (v == "PASS"):
                probs.append(("WRONG VERDICT", RULES[b], v, round(spec, 2), ids))
    return probs, claims, md, tru, edges


def envelope_class(lines, P, pads=None, why=None):
    """-> "in" | "runt" | "out": where this waveform lies against the declared envelope (ISA-V1-DIFF
    2.F, E1-E4; E3 as rewritten after review 7 F1). With bot = min(0.3, vil), top = max(0.7, vih):
      E3: every excursion that leaves [0, bot] either reaches top monotonically (an edge), or turns
          back exactly once, BELOW 0.7, and returns monotonically below bot (a runt); mirror for
          excursions that leave [top, 1]: a runt from high turns back ABOVE 0.3 (review 9 F4: a
          single-turn dip into (vil, 0.3] is a complete fall + rise at the 30 / 70 spec levels that pads
          with a falling threshold below the dip never see). An excursion that crosses 0.3 (from high)
          or 0.7 (from low) goes on monotonically to bot / top. Each segment is no slower than the declared edge (random_phys draws true
          transition times up to the declared ones; a caller with its own P must keep that).
      E4: every level at the PADS lasts at least one clock cycle.
    "in":   every excursion is an edge, or a runt the pads did not see (it crossed no pad threshold:
            nothing happened at the pads; at the spec levels it is no edge either, by the hysteresis);
    "runt": inside, and at least one runt crossed its pad threshold (the short-level taint must flag
            it: its pad level is at most SHORT cycles);
    "out":  an excursion turns back twice or more inside (bot, top) (review 7's d1 / d2: a dither, a
            multi-turn runt; the review-5 dissect bounce), or a pad level is under one cycle.
    `why`, if a list, receives the reason for "out"."""
    vil, vih = 0.242, 0.606
    bot, top = min(0.3, vil), max(0.7, vih)
    worst = "in"

    def out(msg):
        if why is not None:
            why.append(msg)
        return "out"
    for ln, line in lines.items():
        if pads is not None and any(b[0] - a[0] < CYC * 1.0002 for a, b in zip(pads[ln], pads[ln][1:])):
            return out(f"line {ln}: a pad level under one cycle (E4)")
        region, origin, turns, up, seen = "high", None, 0, None, False
        for k, s in enumerate(line.segs):
            t0, t1, v0, tgt, shape, T = s
            if tgt == v0:
                continue
            v1 = Line.v_at_seg(s, t1) if t1 < 1e17 else tgt
            rising = tgt > v0
            vt = P[(ln, 1 if rising else 0)]["vt"]
            crosses_pad = (v0 < vt <= v1) if rising else (v1 <= vt < v0)
            if region == "low" and rising and v1 > bot:
                region, origin, turns, up, seen = "exc", "low", 0, True, False
            elif region == "high" and not rising and v1 < top:
                region, origin, turns, up, seen = "exc", "high", 0, False, False
            elif region == "exc" and rising != up:
                turns += 1
                up = rising
                if (origin == "high" and v0 <= 0.3) or (origin == "low" and v0 >= 0.7):
                    return out(f"line {ln}: an excursion from {origin} turned back at {v0:.3f}, past the spec level "
                               f"{'0.3' if origin == 'high' else '0.7'} its edge would complete at (E3, review 9 F4)")
                if turns > 1:
                    return out(f"line {ln}: an excursion from {origin} turned back twice inside ({bot:.3f}, {top:.3f}) "
                               f"(segment {k}, t {t0:.1f} ns, v {v0:.3f}) (E3)")
            elif region in ("low", "high"):
                continue  # moving further into its own band
            if turns == 0:
                seen = seen or crosses_pad
            if v1 >= top:
                if origin == "low" and turns == 1:
                    return out(f"line {ln}: impossible excursion")  # (cannot reach top after turning down)
                if turns == 1 and seen:
                    worst = "runt"
                region = "high"
            elif v1 <= bot:
                if turns == 1 and seen:
                    worst = "runt"
                region = "low"
    return worst


def make_complete(drives, P):
    """drop both drives of every level too short for the previous transition to swing past 0.242..0.7."""
    out = {}
    for ln in (SDA, SCL):
        d = sorted(drives[ln])
        changed = True
        while changed:
            changed = False
            for i in range(len(d) - 1):
                need = 2.0 * P[(ln, d[i][1])]["T"] + 1.0
                if d[i + 1][0] - d[i][0] < need:
                    del d[i:i + 2]
                    changed = True
                    break
        out[ln] = d
    return out


def job(args):
    k, seed, bus, depth, kind = args
    rng = random.Random(seed)
    legal = kind == "legal"
    drives, t_end = gen(rng, rng.randint(3, 6), adv=rng.choice([0.5, 1.0, 2.0]), legal=legal,
                        long_idle=kind.endswith("idle"))
    if kind in ("glitch", "cglitch"):
        drives = add_glitches(rng, drives, rng.randint(2, 20), wmin=rng.choice([3, 10, 20]),
                              wmax=rng.choice([30, 80, 200]))
    if kind == "runt":  # legal traffic + 3-12 single driver pulses of 20-400 ns away from edges
        drives, t_end = gen(rng, rng.randint(3, 6), legal=True, long_idle=rng.random() < 0.3)
        drives = add_runts(rng, drives, rng.randint(3, 12))
    P, eps = random_phys(rng, bus)
    if kind.startswith("c"):
        drives = make_complete(drives, P)
    try:
        probs, claims, md, tru, edges = strict(bus, drives, t_end, P, eps, depth)
        if False:
            nv = 0
            for rec in md.jlog:
                if rec["hdr"] >> 14 == 2:
                    nv += 1
            if nv:
                probs.append(("VIOLATION ON LEGAL", nv))
    except Exception as e:  # noqa
        import traceback
        probs, claims = [("EXC", repr(e)[:200], traceback.format_exc()[-400:])], Counter()
    comp = "complete" if STRICT_INFO.get("complete") else "interrupted"
    return k, seed, (bus, depth, kind, comp), probs, claims


if __name__ == "__main__":
    import multiprocessing as mp
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    base = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    master = random.Random(base)
    kinds = tuple(sys.argv[3].split(",")) if len(sys.argv) > 3 else ("plain", "glitch", "legal", "idle")
    jobs = []
    for k in range(n):
        bus = ("slow", "fast", "slowfall")[k % 3]
        depth = (1, 2, 4)[(k // 3) % 3]
        kind = kinds[(k // 9) % len(kinds)]
        if kind.endswith("idle") and k % 5:
            kind = kind.replace("idle", "plain")
        jobs.append((k, master.randrange(1 << 30), bus, depth, kind))
    with mp.Pool(10) as pool:
        res = pool.map(job, jobs, chunksize=1)
    runs, bad, cl = Counter(), Counter(), Counter()
    fails = []
    kindsum = Counter()
    for k, sd, key, probs, claims in res:
        runs[key] += 1
        cl[key] += sum(claims.values())
        if probs:
            bad[key] += 1
            fails.append((k, sd, key, probs[:4]))
            for p in probs:
                runt = any(isinstance(x, tuple) and x and x[0] in ("runt", "nopad", "dir") for x in (p[3] if len(p) > 3 and isinstance(p[3], list) else []))
                kindsum[(key[0], key[2], key[3], p[0] + (" (runt/spike edge)" if runt else ""), p[1] if len(p) > 1 else "", p[2] if len(p) > 2 else "")] += 1
    for key in sorted(runs):
        print(key, "runs", runs[key], "failing", bad[key], "claims", cl[key])
    print("TOTAL runs", sum(runs.values()), "failing", sum(bad.values()), "claims", sum(cl.values()))
    for x, c in sorted(kindsum.items(), key=lambda z: -z[1])[:30]:
        print("  ", c, x)
    shown = 0
    for f in fails:
        nr = [p for p in f[3] if not (len(p) > 3 and isinstance(p[3], list) and any(isinstance(x, tuple) and x and x[0] in ("runt", "nopad", "dir") for x in p[3]))]
        if nr and shown < 25:
            print(f[:3], nr[:3])
            shown += 1

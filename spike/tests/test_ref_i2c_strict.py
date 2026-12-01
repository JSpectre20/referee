# SPDX-License-Identifier: Apache-2.0
"""Strict soundness fuzz of the I2C referee (reduced from the second reviewer's checker of 18 Nov,
scratchpad review3/fuzz.py).

check() in test_ref_i2c matches a verdict to an oracle event of the same rule with the same interval
that ended shortly before. This checker is stricter: it records, for every verdict the model pushes,
the two timestamps the JUDGE actually used (X and Y: channel, edge and value), maps each back to the
edge of the WAVE it came from (through the pad model for slow edges: pad cycle -> the cycle the edge
started), and requires that exact pair (start edge, end edge) to be an oracle event of that rule.
Then a PASS / VIOLATION must be right about the SPEC-level interval. A verdict about the wrong pair
of edges cannot hide behind a right number. Every PASS, VIOLATION, and CAN'T TELL that is neither
flagged nor poisoned is checked.

Traffic: whole-cycle edges (the declared slow bus's program) and the slow-edge model of
test_ref_i2c_slow (random thresholds in the declared range, RC / linear edges; half of those with
the 250 ns SCL fall declared), half of all runs with 1-5 cycle glitches placed next to real edges,
queue depths 1, 2 and 4. The CI run is small; `python3 spike/tests/test_ref_i2c_strict.py N` runs N
waveforms on every core (the review used 1,200).
"""

import contextlib
import io
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import model_v1  # noqa: E402
import test_ref_i2c as T  # noqa: E402
import test_ref_i2c_slow as S  # noqa: E402

M16 = 0xFFFF
SDA, SCL = S.SDA, S.SCL
START_LINE = {0: SDA, 1: SCL, 3: SCL, 4: SCL, 5: SDA, 6: SCL, 7: SCL, 8: SDA, 10: SCL, 11: SCL}
END_LINE = {0: SCL, 1: SDA, 3: SCL, 4: SCL, 5: SCL, 6: SDA, 7: SDA, 8: SDA, 10: SDA, 11: SDA}
IDLE = 300  # run_referee's idle cycles before the wave


class Recorder(model_v1.Model):
    """The model, plus a log of every pushed verdict with the (channel, edge, timestamp) of X and Y."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.jlog = []

    def _judge(self, f):
        super()._judge(f)
        self.j_pend["rec"] = dict(b=f["b"], X=self._abs_tag(self.tag["X"]), Y=self._abs_tag(self.tag["Y"]), absn=self.abs_now, now=self.now)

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


def _latency():
    """Cycles from a level change at wave index c to the timestamp edge_ts latches for it."""
    md = Recorder(words=T.REFEREE_WORDS)
    md.run()
    for _ in range(IDLE):
        md.step(0, 0)
    for _ in range(10):
        md.step(1 << (4 + SCL), 0)
    t = [t for t, e in md.levels[SCL] if e == 0][-1]  # abs cycle of the rise pulse
    return t - IDLE


LAT = _latency()


def strict_run(src, sda, scl, bus, depth):
    """-> (problems, claims). bus None: whole-cycle edges (the pads see the wave itself)."""
    if bus is None:
        psda, pscl = sda, scl
        pad2start = {ln: {c: c for c in range(1, len(w)) if w[c] != w[c - 1]} for ln, w in ((SDA, sda), (SCL, scl))}
        Tt = {SDA: {0: 0, 1: 0}, SCL: {0: 0, 1: 0}}
    else:
        psda, pscl = bus.pad_waves(sda, scl)
        pad2start = {ln: {p: c for c, p in bus.edge_cycles(w, ln).items()} for ln, w in ((SDA, sda), (SCL, scl))}
        Tt = bus.T
    with contextlib.redirect_stdout(io.StringIO()):
        a, md, words, verdicts = T.run_referee(psda, pscl, T.PK, depth, src=src, model=Recorder)
    waves = {SDA: sda, SCL: scl}
    orc = {}  # (start, end) -> the oracle's rules for that pair of edges
    for b, m, end in T.oracle(sda, scl):
        orc.setdefault((None if m is None else end - m, end), set()).add(b)
    N = S.bound_times(src)
    probs, claims = [], 0
    for rec in md.jlog:
        b, hdr = rec["b"], rec["hdr"]
        v = ["INDET", "PASS", "VIOL"][hdr >> 14]
        poisoned, flagged = hdr >> 10 & 1, bool(hdr & 0x3808)
        if b not in T.RULES:
            probs.append(("a verdict on a bound that is no rule", b))
            continue
        if poisoned:
            if v != "INDET":
                probs.append(("poisoned claim", T.RULES[b], v))
            continue
        if flagged and v == "INDET":
            continue
        claims += 1
        ends = []
        for tag in (rec["X"], rec["Y"]):
            if tag is None:
                ends.append(None)
                continue
            ch, edge, val = tag
            if isinstance(val, tuple):  # the unwrapped cycle from the edge history
                p = val[1] - IDLE - LAT
            else:
                p = rec["absn"] - ((rec["now"] - val) & M16) - IDLE - LAT  # the wave cycle the pads saw it in
            c = pad2start[ch].get(p)
            if c is not None and waves[ch][c] != 1 - edge:  # edge 0 = a rise: the new level is 1
                c = None
            ends.append((ch, c))
        ok = (None not in ends and ends[0][0] == START_LINE[b] and ends[1][0] == END_LINE[b]
              and ends[0][1] is not None and ends[1][1] is not None
              and any(T.rule_matches(r, b, v) for r in orc.get((ends[0][1], ends[1][1]), ())))
        if not ok:
            probs.append(("WRONG PAIR", T.RULES[b], v, ends, rec["absn"] - IDLE - LAT))
            continue
        if v != "INDET":
            sx, ey = ends[0][1], ends[1][1]
            (sl, _, slev), (el, _, elev) = S.ENDS[b]
            spec = (ey + (Tt[el][waves[el][ey]] if elev == "last" else 0)) - (sx + (Tt[sl][waves[sl][sx]] if slev == "last" else 0))
            if (spec >= N[b]) != (v == "PASS"):
                probs.append(("WRONG VERDICT", T.RULES[b], v, spec, N[b]))
    return probs, claims


def add_glitches(sda, scl, rng, n):
    """1-5 cycle pulses, most of them within 3 cycles of a real edge of the other line."""
    sda, scl = list(sda), list(scl)
    edges = [(ln, c) for ln, w in ((SDA, sda), (SCL, scl)) for c in range(251, len(w) - 10) if w[c] != w[c - 1]]
    for _ in range(n):
        if rng.random() < 0.6 and edges:
            ln, c = rng.choice(edges)
            line, c0 = (scl if ln == SDA else sda), c + rng.randint(-3, 3)
        else:
            line = sda if rng.random() < 0.5 else scl
            c0 = rng.randrange(250, len(line) - 10)
        if not 250 <= c0 < len(line) - 10:
            continue
        for k in range(c0, min(c0 + rng.randint(1, 5), len(line))):
            line[k] = 1 - line[c0 - 1]
    for c in range(1, len(sda) - 1):  # the oracle's convention: SDA never changes in the cycle SCL rises
        if sda[c] != sda[c - 1] and scl[c] and not scl[c - 1]:
            sda[c] = sda[c - 1]
    return sda, scl


KINDS = ("whole", "slow", "slow fall")


def job(args):
    k, seed = args
    rng = random.Random(seed)
    kind, depth, glitch = KINDS[k % 3], (1, 2, 4)[(k // 3) % 3], (k // 9) % 2
    sparse = (k // 18) % 2  # v1 (M): transactions 1-10 ms apart (timestamps stale, 16-bit values wrapped)
    floor = rng.randint(6, 20) if kind == "slow fall" else rng.randint(2, 8)
    hd = rng.choice([(0, 0), (0, 33), (0, 100), (0, 800), (300, 800)])
    if sparse:
        extra = rng.choice([(), (T.zeros_read(rng.randint(4, 40)),), ((T.zeros_read(4), 20, T.STRETCH),)])
        sda, scl = T.sparse_i2c_wave(rng, 3, spread=rng.uniform(0, 0.98), hd_dat_ns=hd, floor=floor, extra=extra)
    else:
        sda, scl = T.i2c_wave(rng, 6, spread=rng.uniform(0, 0.98), hd_dat_ns=hd, floor=floor)
    if glitch:
        sda, scl = add_glitches(sda, scl, rng, rng.randint(1, 15))
    bus, src = None, S.PK_SRC
    if kind == "slow":
        bus = S.random_bus(rng, {SDA: S.TR, SCL: S.TR}, {SDA: S.TF, SCL: S.TF})
    elif kind == "slow fall":
        bus, src = S.random_bus(rng, {SDA: S.TR, SCL: S.TR}, {SDA: S.TF, SCL: S.TF_SLOW}), S.SLOW_FALL_SRC
    try:
        probs, claims = strict_run(src, sda, scl, bus, depth)
    except AssertionError as e:
        probs, claims = [("ASSERT", str(e)[:160])], 0
    return k, seed, (kind + (" sparse" if sparse else ""), depth, glitch), probs, claims


def fuzz(n, seed=20261118, pool=None):
    master = random.Random(seed)
    jobs = [(k, master.randrange(1 << 30)) for k in range(n)]
    res = pool.map(job, jobs, chunksize=2) if pool else [job(j) for j in jobs]
    runs, bad, claims = Counter(), Counter(), Counter()
    failures = []
    for k, sd, key, probs, c in res:
        runs[key] += 1
        claims[key] += c
        if probs:
            bad[key] += 1
            failures.append((k, sd, key, probs[:3]))
    return runs, bad, claims, failures


def summary(runs, bad, claims):
    lines = [f"  {kind:9} depth {d} glitches {g}: runs {runs[(kind, d, g)]:4}, failing {bad[(kind, d, g)]}, "
             f"claims checked {claims[(kind, d, g)]}" for kind, d, g in sorted(runs)]
    lines.append(f"  TOTAL runs {sum(runs.values())}, failing {sum(bad.values())}, claims checked {sum(claims.values())}")
    return "\n".join(lines)


def test_strict_fuzz_every_verdict_is_about_an_oracle_pair(capsys):
    """CI size: 36 waveforms (every kind x depth x glitch combination; jobs 18-35 sparse: transactions
    1-10 ms apart, some with a long read of 0x00 or a 300 us clock stretch). The big run's numbers
    are in spike/ISA-V1-DIFF.md 2.P."""
    runs, bad, claims, failures = fuzz(36)
    with capsys.disabled():
        print("\nstrict fuzz (X / Y mapped to the wave's edges):\n" + summary(runs, bad, claims))
        for f in failures[:5]:
            print("   ", f)
    assert not failures
    assert sum(claims.values()) > 3000


def no_start_test(src):
    """The referee with the SCL fall's stateless choice removed: an SDA fall 300 ns or more before
    the fall is taken for a START whether or not it came after SCL's last rise (no J)."""
    old = ("        jc   l_aft\n        jna  f_high          ; certainly before: no SDA edge since SCL rose: tHIGH\n"
           "        jmp  next            ; too close to tell: no verdict\n")
    assert old in src
    return src.replace(old, "        jmp  l_aft\n")


def unguarded_start_test(src):
    """The same choice made by a WRONG J bound: bound 9 (the order at the pads, no guard band)
    instead of bound 14 (SCL rise first -> SDA any first, guarded from the .bus declaration)."""
    old = "        judge 14, flag       ; J: L certainly after SCL's last rise?"
    assert old in src
    return src.replace(old, "        judge 9, flag        ; J: L certainly after SCL's last rise?")


def test_negative_controls_the_scl_falls_stateless_choice_is_needed():
    """Task of 18 Nov: without J at SCL's fall (whole-cycle traffic), and with J on the unguarded
    bound 9 (the slow-edge H1 waves: a repeated START just after a slow SCL rise reaches the pads
    before it), the strict checker finds verdicts about the wrong pair of edges (tHIGH for tHD;STA
    or the reverse); the program as written gives none on the same waves."""
    found = {"no J": 0, "J on an unguarded bound": 0}
    for k in range(16):
        rng = random.Random(700 + k)
        sda, scl = T.i2c_wave(rng, 8, spread=0.9, hd_dat_ns=(0, 800), floor=4)
        p, _ = strict_run(no_start_test(S.PK_SRC), sda, scl, None, 2)
        found["no J"] += sum(x[0] == "WRONG PAIR" for x in p)
    for tsu in (2, 3, 4, 5, 6, 8):  # the second review's H1: a repeated START just after a slow SCL rise
        src, sda, scl, bus = S._h1(tsu)
        p, _ = strict_run(unguarded_start_test(src), sda, scl, bus, 2)
        found["J on an unguarded bound"] += sum(x[0] in ("WRONG PAIR", "WRONG VERDICT") for x in p)
        assert strict_run(src, sda, scl, bus, 2)[0] == []
    assert all(found.values()), found


if __name__ == "__main__":
    import multiprocessing as mp
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 600
    with mp.Pool() as pool:
        runs, bad, claims, failures = fuzz(n, pool=pool)
    print(f"strict fuzz, {n} waveforms (latency {LAT}):\n" + summary(runs, bad, claims))
    for f in failures[:20]:
        print("   ", f)

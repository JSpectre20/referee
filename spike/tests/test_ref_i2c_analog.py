# SPDX-License-Identifier: Apache-2.0
"""The fifth independent review's findings (18 Nov) as regression tests, on its own analog checker
(analog_i2c.py: continuous time, RC / linear segments, Schmitt pads, 30/70 hysteresis spec edges,
the UM10204 truth with our window definition, every verdict's X / Y mapped to the analog edges).
Each test names the review script it comes from (scratchpad review5/; review 7's in
referee-handoff/.../reviews/review7-scripts/, rebuilt here on analog_i2c's line model)."""

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analog_i2c as I  # noqa: E402

FAST = {(ln, dr): dict(T=5.0, shape="lin", vt=0.45, dl=0.0) for ln in (0, 1) for dr in (0, 1)}


def _ends_with_stop(d, t, lv):
    d[I.SCL].append((t, 0)); t += 300
    if lv:
        d[I.SDA].append((t, 0))
    t += 1100; d[I.SCL].append((t, 1)); t += 700; d[I.SDA].append((t, 1)); t += 3000
    return t


def window_wave(kind, gap_ns):
    """review5/stopfall.py: a legal transfer ending with an SDA edge while SCL is high (kind "stop":
    a STOP, tSU;STO 700 ns; kind "start": an SDA fall 700 ns after SCL rose), then SCL pulled low
    gap_ns later, low 2 us, high 2 us, then a START (tBUF, tSU;STA met) and a short transfer."""
    d = {I.SDA: [], I.SCL: []}
    t = 5000.0
    d[I.SDA].append((t, 0)); t += 900
    lv = 0
    bits = [1, 0, 1, 1, 0, 0, 1, 0, 0, "stop"] if kind == "stop" else [1, 0, 1, 1, 0, 0, 1, 0, 1]
    for b in bits:
        d[I.SCL].append((t, 0)); t += 300
        want = 0 if b == "stop" else b
        if want != lv:
            d[I.SDA].append((t, want)); lv = want
        t += 1100; d[I.SCL].append((t, 1)); t += 700
    lv = 1 - lv
    d[I.SDA].append((t, lv))                       # the window edge (SCL high)
    t += gap_ns; d[I.SCL].append((t, 0))
    t += 2000; d[I.SCL].append((t, 1))
    if lv == 0:
        t += 700; d[I.SDA].append((t, 1)); lv = 1    # a STOP, then tBUF 2 us
    t += 2000; d[I.SDA].append((t, 0)); t += 900   # START
    lv = 0
    for b in [1, 0, 0, 0, 0, 0, 0, 0, 0]:
        d[I.SCL].append((t, 0)); t += 300
        if b != lv:
            d[I.SDA].append((t, b)); lv = b
        t += 1100; d[I.SCL].append((t, 1)); t += 700
    return d, _ends_with_stop(d, t, lv)


def viols(md):
    return [(I.RULES.get(r["b"]), r["b"]) for r in md.jlog if r["hdr"] >> 14 == 2]


@pytest.mark.parametrize("depth", [1, 2])
@pytest.mark.parametrize("gap", [200.0, 250.0, 400.0])
def test_review5_stopfall_a_stop_then_scl_fall_is_no_violation(gap, depth):
    """review5/stopfall.py (finding 2): 200 and 250 ns gave a tHD;DAT VIOLATION on legal traffic."""
    d, te = window_wave("stop", gap)
    probs, claims, md, tru, edges = I.strict("fast", d, te, FAST, 0.0, depth)
    assert probs == [] and viols(md) == []
    assert any(k[0] == 11 for k in tru) == (gap < 300)


@pytest.mark.parametrize("depth", [1, 2, 4])
@pytest.mark.parametrize("gap", [200.0, 250.0])
def test_review5_stopfall_twin_an_sda_fall_gives_the_both_rules_violation(gap, depth):
    """The twin: an SDA fall in the window: one VIOLATION, bound 10 "tHD;STA|tHD;DAT". (At queue
    depth 1 the SCL fall 200 ns after the held SDA event is lost: no verdict, never a wrong one.)"""
    d, te = window_wave("start", gap)
    probs, claims, md, tru, edges = I.strict("fast", d, te, FAST, 0.0, depth)
    assert probs == []
    assert viols(md) == ([] if md.lost else [("tHD;STA|tHD;DAT", 10)])
    assert md.lost == 0 or depth == 1


# ------------------------------------------------------------------ finding 3: runts and bounces (the per-channel taint)

def runt_wave(w_ns):
    """review5/runt.py: a legal transfer with ONE SCL pulse driven high for w_ns in the middle of a
    2 us low period (the line never reaches 70%: no SCL edge at the spec levels)."""
    d = {I.SDA: [], I.SCL: []}
    t = 5000.0
    d[I.SDA].append((t, 0)); t += 900
    lv = 0
    for i, b in enumerate([1, 0, 1, 1, 0, 0, 1, 0, 0]):
        d[I.SCL].append((t, 0)); t += 300
        if b != lv:
            d[I.SDA].append((t, b)); lv = b
        if i == 4:
            d[I.SCL] += [(t + 500, 1), (t + 500 + w_ns, 0)]
            t += 1700
        else:
            t += 1100
        d[I.SCL].append((t, 1)); t += 900
    return d, _ends_with_stop(d, t, lv)


RUNT_P = {(0, 1): dict(T=186.4, shape="exp", vt=0.40, dl=0.0), (0, 0): dict(T=20.0, shape="exp", vt=0.30, dl=0.0),
          (1, 1): dict(T=186.4, shape="exp", vt=0.40, dl=0.0), (1, 0): dict(T=20.0, shape="exp", vt=0.30, dl=0.0)}


@pytest.mark.parametrize("w", [60, 100, 150, 200, 230])
def test_review5_runt_an_interrupted_scl_rise_is_flagged(w):
    """review5/runt.py (finding 3): a 200 ns SCL pulse on the slow bus peaks at 0.60 VDD: the pads
    (Schmitt 0.40 / 0.30) see a high level of about 13 cycles, and the 5-cycle taint let tLOW and
    tHIGH VIOLATIONs through about an SCL edge that does not exist. The taint threshold derived from
    the .line (SCL_SHORT = 20 cycles on this bus) flags it: CAN'T TELL. The waveform is inside the
    declared envelope with a runt the pads see ("runt") from 150 ns on."""
    d, te = runt_wave(w)
    probs, claims, md, tru, edges = I.strict("slow", d, te, RUNT_P, 0.0, 2)
    assert probs == [], probs[:3]
    # 60 ns: the pulse never reaches a spec level; 100 ns: it crosses 30% but not the 0.40 pad
    # threshold and turns back once (E3 since review 7: a runt the pads did not see; inside, nothing
    # happened at either the pads or the spec levels); from 150 ns the pads see it: a runt the taint
    # must flag
    assert I.STRICT_INFO["envelope"] == ("runt" if w >= 150 else "in"), I.STRICT_INFO


def test_review5_runt_negative_control_the_fixed_5_cycle_taint():
    """The same 200 ns runt with the 17 Nov taint (5 cycles on every channel: the program without its
    `tshort` lines) gives the review's wrong pairs."""
    src = I.SRC.replace(".tshort 0, SDA_SHORT", "; no .tshort").replace(".tshort 1, SCL_SHORT", "; no .tshort")
    assert ".tshort 0" not in src.split(".bound 14")[1]
    d, te = runt_wave(200)
    probs, claims, md, tru, edges = I.strict("slow", d, te, RUNT_P, 0.0, 2, src=src)
    assert any(p[0] == "WRONG PAIR" for p in probs)


def bounce_wave(tlow_ns):
    """review5/bounce.py: an SCL rise that bounces: a 33 ns high spike, a 10 ns dip placed between two
    samples (no flip-flop sees it), then the real rise; tLOW drawn just above 1300 ns."""
    d = {I.SDA: [], I.SCL: []}
    C = I.CYC
    t = 5000.0 + 0.2 * C
    d[I.SDA].append((t, 0)); t += 900
    lv = 0
    for i, b in enumerate([1, 0, 1, 1, 0, 0, 1, 0, 0]):
        d[I.SCL].append((t, 0)); tf = t; t += 300
        if b != lv:
            d[I.SDA].append((t, b)); lv = b
        t = tf + (tlow_ns if i == 4 else 1400)
        if i == 4:
            k = int(t / C) + 1
            t = k * C + 0.6 * C
            d[I.SCL] += [(t - 43.0, 1), (t - 10.0, 0)]
        d[I.SCL].append((t, 1)); t += 900
    d[I.SCL].append((t, 0)); t += 300
    if lv:
        d[I.SDA].append((t, 0)); lv = 0
    t += 1400; d[I.SCL].append((t, 1)); t += 800; d[I.SDA].append((t, 1)); t += 3000
    return d, t


BOUNCE_P = {(ln, dr): dict(T=1.0, shape="lin", vt=0.45, dl=0.0) for ln in (0, 1) for dr in (0, 1)}


@pytest.mark.parametrize("tlow", [1300, 1310, 1320, 1335])
def test_review5_bounce_a_sub_50ns_spike_gives_no_wrong_verdict(tlow):
    """review5/bounce.py (finding 7): under our tSP definition (a level shorter than 50 ns is a spike,
    removed shortest first, ISA-V1-DIFF 2.F) the bounce is part of the rise the pads see, and no
    verdict is wrong. (The review's checker removed the FIRST spike found, which made the defined edge
    the last crossing: 43 ns after the pads' one; with no spike filter at all, the 10 ns dip is a
    level no flip-flop can see: outside the envelope.)"""
    d, te = bounce_wave(tlow)
    probs, claims, md, tru, edges = I.strict("fast", d, te, BOUNCE_P, 0.0, 2)
    assert probs == [], probs[:3]


def _dissect_case():
    rng = __import__("random").Random(788566596)
    drives, t_end = I.gen(rng, rng.randint(3, 6), adv=rng.choice([0.5, 1.0, 2.0]))
    drives = I.add_glitches(rng, drives, rng.randint(2, 20), wmin=rng.choice([3, 10, 20]), wmax=rng.choice([30, 80, 200]))
    P, eps = I.random_phys(rng, "slow")
    return drives, t_end, P, eps


def test_review5_dissect_the_sda_bounce_is_outside_the_envelope_and_right_when_declared():
    """review5/dissect.py 788566596 slow 4 glitch: an SDA fall interrupted by a 27 ns bounce that the
    pads never see; the pads put the fall 6.4 cycles after its 70% crossing (the declared 20 ns fall
    allows about 1.5). That is OUTSIDE the declared envelope (the transition turned round between the
    spec levels before the pads saw it): the wrong verdict there is the residual assumption, written
    in ISA-V1-DIFF 2.F. Declared as what it is (an SDA fall of up to 60 ns), the same waveform gives no
    wrong verdict."""
    drives, t_end, P, eps = _dissect_case()
    probs, claims, md, tru, edges = I.strict("slow", drives, t_end, P, eps, 4)
    assert I.STRICT_INFO["envelope"] == "out" and probs  # the review's case, still wrong, outside
    src = I.SRC.replace(".line SDA, 0, rise rc 2200 100e-12, fall scope 20ns", ".line SDA, 0, rise rc 2200 100e-12, fall scope 60ns")
    probs, claims, md, tru, edges = I.strict("slow", drives, t_end, P, eps, 4, src=src)
    assert probs == []


def _envelope_job(k, seed):
    import random
    rng = random.Random(seed)
    bus, depth = ("slow", "fast", "slowfall")[k % 3], (1, 2, 4)[(k // 3) % 3]
    drives, t_end = I.gen(rng, rng.randint(3, 6), adv=rng.choice([0.5, 1.0, 2.0]))
    drives = I.add_glitches(rng, drives, rng.randint(2, 20), wmin=rng.choice([17.5, 20, 30]), wmax=rng.choice([30, 80, 200]))
    P, eps = I.random_phys(rng, bus)
    probs, claims, md, tru, edges = I.strict(bus, drives, t_end, P, eps, depth)
    return I.STRICT_INFO["envelope"], probs


def test_envelope_fuzz_no_wrong_verdict_inside_the_declared_envelope(capsys):
    """Glitchy analog traffic (pulses of 17.5-200 ns near edges, every edge shape and threshold the
    declaration allows): every wave classified by analog_i2c.envelope_class; inside the envelope
    ("in", and "runt": interrupted transitions the pads see) no wrong verdict. The 600-wave run is in
    ISA-V1-DIFF 2.F. CI size: 30 waves."""
    import random
    from collections import Counter
    m = random.Random(11)
    runs, bad = Counter(), Counter()
    for k in range(30):
        cls, probs = _envelope_job(k, m.randrange(1 << 30))
        runs[cls] += 1
        bad[cls] += bool(probs)
        assert cls == "out" or not probs, (k, cls, probs[:2])
    with capsys.disabled():
        print(f"\nenvelope fuzz: runs {dict(runs)}, failing {dict(bad)} (only 'out' may fail)")


# ------------------------------------------------------------------ finding 1: the SDA event's early release

def wtiming_wave(kind, k):
    """review5/wtiming.py: whole-cycle edges; an SDA edge while SCL is high (kind "stop": a rise;
    "start": a fall), SCL's fall k cycles later (k = 2..25: up to RX_W, so by the window definition a
    window edge), then a short transfer."""
    C = I.CYC
    d = {I.SDA: [], I.SCL: []}
    t = 5000.0 + 0.5 * C
    d[I.SDA].append((t, 0)); t += 40 * C
    lv = 0
    for b in (1, 0, 1, 0):
        d[I.SCL].append((t, 0)); t += 20 * C
        if b != lv:
            d[I.SDA].append((t, b)); lv = b
        t += 80 * C; d[I.SCL].append((t, 1)); t += 50 * C
    if kind == "start":
        d[I.SCL].append((t, 0)); t += 20 * C; d[I.SDA].append((t, 1)); lv = 1; t += 80 * C
        d[I.SCL].append((t, 1)); t += 50 * C
        d[I.SDA].append((t, 0)); lv = 0
    else:
        d[I.SDA].append((t, 1)); lv = 1
    t += k * C
    d[I.SCL].append((t, 0)); t += 20 * C
    for b in (0, 1, 0):
        if b != lv:
            d[I.SDA].append((t, b)); lv = b
        t += 80 * C; d[I.SCL].append((t, 1)); t += 50 * C
        d[I.SCL].append((t, 0)); t += 20 * C
    if lv:
        d[I.SDA].append((t, 0)); lv = 0
    t += 80 * C; d[I.SCL].append((t, 1)); t += 50 * C; d[I.SDA].append((t, 1)); t += 400 * C
    return d, t


WT_P = {(ln, dr): dict(T=0.01, shape="lin", vt=0.5, dl=0.0) for ln in (0, 1) for dr in (0, 1)}


def wtiming_failing(late=False, early=False):
    class R(I.Rec):
        W_LATE, WAITP_EARLY = late, early
    failing = runs = 0
    for kind in ("stop", "start"):
        for k in range(2, 26):
            for depth in (1, 2):
                d, te = wtiming_wave(kind, k)
                probs, claims, md, tru, edges = I.strict("fast", d, te, WT_P, 0.0, depth, model=R)
                runs += 1
                failing += bool(probs)
    return failing, runs


def test_review5_wtiming_the_two_one_cycle_relations_hold_and_are_needed(capsys):
    """review5/wtiming.py (finding 1): the SDA event's early release (`tmon` / `waitp 13, 0` / `jw`)
    is sound because (1) WAITP on inputs 12-15 sees a judge channel's new level in the cycle edge_ts
    reports its edge and (2) an edge reported in cycle k sets W before a BR issued in cycle k + 1
    reads it (ISA-V1-DIFF 2.W; the lockstep / formal property RTL v1 must carry). The model as it is:
    no failing run. Negative controls: the W mark one cycle late, or WAITP one synchronizer stage
    early: wrong-pair PASSes (the review found 20 and 16 of 96)."""
    ok, runs = wtiming_failing()
    late, _ = wtiming_failing(late=True)
    early, _ = wtiming_failing(early=True)
    with capsys.disabled():
        print(f"\nwtiming: {runs} runs; failing: model {ok}, W one cycle late {late}, WAITP one stage early {early}")
    assert ok == 0 and late > 0 and early > 0


# ------------------------------------------------------------------ review 7, F1: the envelope's E3

RC = I.BUSES["slow"]["rise"][I.SDA]


def _p(sda_th, scl_th):
    P = {}
    for ln, (vr, vf) in ((I.SDA, sda_th), (I.SCL, scl_th)):
        P[(ln, 1)] = dict(T=RC, shape="exp", vt=vr, dl=0.0)
        P[(ln, 0)] = dict(T=20.0, shape="lin", vt=vf, dl=0.0)
    return P


def d1_wave(dith, tbuf=900):
    """review7/d1_dither_below_30.py: a STOP's SDA rise that the pad (rise threshold 0.25, inside
    0.242..0.606) has seen dithers BELOW 30% (RC rise / 20 ns linear fall segments of 8 / 1.35 ns,
    between about 0.243 and 0.27 VDD: the pad stays high) for `dith` ns, then completes; tBUF 900 ns
    (< 1300) at the spec levels."""
    sda, scl = [], []
    t = 5000.0
    sda.append((t, 0)); scl.append((t + 1000, 0)); scl.append((t + 2600, 1))
    ts = t + 3600
    sda.append((ts, 1))
    tt = ts + 70
    while tt < ts + 70 + dith:
        sda.append((tt, 0)); sda.append((tt + 1.35, 1)); tt += 9.35
    s2 = tt + 190 + tbuf
    sda.append((s2, 0)); scl.append((s2 + 1000, 0)); scl.append((s2 + 2600, 1)); sda.append((s2 + 3600, 1))
    return {I.SDA: sda, I.SCL: scl}, s2 + 30000, _p((0.25, 0.242), (0.5, 0.4))


def d2_wave(dw):
    """review7/d2_multiturn_runt.py: an SCL runt inside a LEGAL 2.9 us low period, seen by the pads
    (rise threshold 0.30), then dithering around 0.45-0.5 VDD for `dw` ns (never 70%), then back low."""
    sda, scl = [], []
    t = 5000.0
    sda.append((t, 0)); scl.append((t + 1000, 0)); sda.append((t + 1300, 1))
    tr = t + 1600
    scl.append((tr, 1))
    tt = tr + 150
    while tt < tr + 150 + dw:
        scl.append((tt, 0)); scl.append((tt + 2.0, 1)); tt += 20.0
    scl.append((tt, 0))
    rise = t + 1000 + 2900
    scl.append((rise, 1)); scl.append((rise + 1200, 0)); sda.append((rise + 1500, 0))
    scl.append((rise + 3000, 1)); sda.append((rise + 4000, 1))
    return {I.SDA: sda, I.SCL: scl}, rise + 30000, _p((0.5, 0.4), (0.30, 0.25))


def _env(d, P):
    lines = {ln: I.Line(d[ln], P[(ln, 1)], P[(ln, 0)]) for ln in (I.SDA, I.SCL)}
    pads = {ln: I.pad_events(lines[ln], P[(ln, 1)]["vt"], P[(ln, 0)]["vt"], 0, 0) for ln in (I.SDA, I.SCL)}
    return I.envelope_class(lines, P, pads)


@pytest.mark.parametrize("wave,x", [(d1_wave, 300), (d1_wave, 1000), (d2_wave, 300), (d2_wave, 700)])
def test_review7_f1_multi_turn_excursions_are_outside_the_envelope(wave, x):
    """Review 7 F1 (BLOCKER): the 19 Nov E3 let an excursion turn back any number of times once the
    pads had seen it; the short-level taint's argument assumes ONE turn. A dither below 30% after the
    pad saw the rise (d1) and a multi-turn SCL runt (d2) give wrong verdicts (d1: a wrong-pair tBUF
    PASS on a 900 ns tBUF; d2: an unflagged tLOW VIOLATION on legal traffic). Under the corrected E3
    (an excursion leaving [0, bot] reaches top monotonically or turns back exactly once) both are
    OUTSIDE: envelope_class must say so. The wrong verdicts are asserted too, so the regression shows
    that the classification, not luck, is what excludes them."""
    d, te, P = wave(x)
    assert _env(d, P) == "out"
    probs, claims, md, tru, edges = I.strict("slow", d, te, P, 0.0, 2)
    assert I.STRICT_INFO["envelope"] == "out"
    assert any(p[0] == "WRONG PAIR" for p in probs), probs  # (d1 at 300 ns: unflagged CAN'T TELLs on a wrong pair)
    if x >= 700:
        assert any(p[0] == "WRONG PAIR" and p[2] in ("PASS", "VIOL") for p in probs), probs


@pytest.mark.parametrize("wave", [d1_wave, d2_wave])
def test_review7_f1_one_turn_is_inside_and_tainted(wave):
    """The same waves with no dither (d1: a plain STOP rise, tBUF 900 ns: VIOLATION; d2: ONE turn, a
    single-turn SCL runt the pads see) are inside, and no verdict is wrong: the runt is tainted."""
    d, te, P = wave(0)
    probs, claims, md, tru, edges = I.strict("slow", d, te, P, 0.0, 2)
    assert probs == [], probs[:3]
    assert I.STRICT_INFO["envelope"] == ("in" if wave is d1_wave else "runt")
    if wave is d1_wave:
        assert claims["VIOL"] >= 1  # the 900 ns tBUF is reported


def test_review7_single_turn_runt_sweep_always_tainted():
    """review7/d4_single_runt_sweep.py on analog_i2c: single-turn SCL high runts of 150-262 ns (turning
    just below 70%) at three places in a legal low period, both pad thresholds at vil = 0.242 (the
    longest pad-visible runt level): inside the envelope ("runt") and no wrong verdict."""
    n = 0
    for w in (150, 200, 240, 262):
        for at in (600, 1200, 1900):
            sda, scl = [], []
            t = 5000.0
            sda.append((t, 0)); scl.append((t + 1000, 0)); sda.append((t + 1300, 1))
            scl.append((t + 1000 + at, 1)); scl.append((t + 1000 + at + w, 0))
            rise = t + 1000 + 3000
            scl.append((rise, 1)); scl.append((rise + 1200, 0)); sda.append((rise + 1500, 0))
            scl.append((rise + 3000, 1)); sda.append((rise + 4000, 1))
            d = {I.SDA: sda, I.SCL: scl}
            P = _p((0.242, 0.242), (0.242, 0.242))
            probs, claims, md, tru, edges = I.strict("slow", d, rise + 30000, P, 0.0, 2)
            assert I.STRICT_INFO["envelope"] == "runt", (w, at)
            assert probs == [], (w, at, probs[:3])
            n += 1
    assert n == 12


# ------------------------------------------------------------------ review 9, F4: E3's runt band

def dip_wave(w_dip, frac=0.5):
    """review9/t7_dip_below_30.py: a legal transaction on the slowfall bus; in one 2 us SCL high period
    the driver pulls SCL low for w_dip ns (an RC fall of the declared 250 ns, one turn, RC rise back)."""
    d = {I.SDA: [], I.SCL: []}
    t = 3000.0
    d[I.SDA].append((t, 0)); t += 900
    sda = 0
    for i, b in enumerate([1, 0, 1, 1, 0, 0, 1, 0, 0]):
        d[I.SCL].append((t, 0))
        if b != sda:
            d[I.SDA].append((t + 400, b)); sda = b
        t += 2000
        d[I.SCL].append((t, 1))
        if i == 4 and w_dip:
            td = t + 2000 * frac
            d[I.SCL] += [(td, 0), (td + w_dip, 1)]
        t += 2000
    d[I.SCL].append((t, 0))
    if sda != 0:
        d[I.SDA].append((t + 400, 0))
    t += 2000
    d[I.SCL].append((t, 1)); t += 1000
    d[I.SDA].append((t, 1))
    return d, t + 30000


DIP_P = {(I.SCL, 0): dict(T=250.0, shape="exp", vt=0.242, dl=0.0), (I.SCL, 1): dict(T=RC, shape="exp", vt=0.5, dl=0.0),
         (I.SDA, 0): dict(T=20.0, shape="exp", vt=0.5, dl=0.0), (I.SDA, 1): dict(T=RC, shape="exp", vt=0.5, dl=0.0)}


def _dip_turn(d):
    line = I.Line(d[I.SCL], DIP_P[(I.SCL, 1)], DIP_P[(I.SCL, 0)])
    ends = [I.Line.v_at_seg(s, s[1]) for s in line.segs[:-1] if s[3] < s[2]]
    return min(v for v in ends if v > 0.1)  # the dip: the only fall that turns back before reaching low


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_review9_f4_a_dip_past_30_percent_is_outside_the_envelope(depth):
    """Review 9 F4 (BLOCKER): with bot = min(0.3, vil) = 0.242 the 27 Nov E3 called a single-turn dip from
    HIGH into (0.242, 0.3] a runt, and with the SCL pad's falling threshold at vil the pads see nothing
    ("in"); at the 30 / 70 spec levels it is a complete fall, a low of more than 50 ns, and a rise: the
    referee's tHIGH (pad rise -> pad fall) is about a pair the truth does not have. Corrected E3: a runt
    from high turns back ABOVE 0.3 (one that crosses 0.3 goes on to bot): this wave is OUTSIDE. The wrong
    pair is asserted too (the classification, not luck, excludes it); the review-7 rule (a turn anywhere
    above bot) would have called it inside (negative control: the turn lies in (vil, 0.3])."""
    d, te = dip_wave(405.0)
    v = _dip_turn(d)
    assert 0.242 < v <= 0.3, v          # inside the old runt band, past the spec level 0.3
    assert _env(d, DIP_P) == "out"
    probs, claims, md, tru, edges = I.strict("slowfall", d, te, DIP_P, 0.0, depth)
    assert I.STRICT_INFO["envelope"] == "out"
    assert any(p[0] == "WRONG PAIR" and p[2] in ("PASS", "VIOL") for p in probs), probs


@pytest.mark.parametrize("w", [200.0, 300.0])
def test_review9_f4_a_shallower_dip_is_a_runt_inside_and_right(w):
    """The same wave with a dip that turns back above 0.3 (200 / 300 ns): inside the envelope (a runt the
    pads do not see, no spec edge either), and no wrong verdict. (A 380 ns dip turns at 0.27: outside by
    the corrected E3, although its spec-level low is a sub-50 ns spike and the referee happens to be
    right on it.)"""
    d, te = dip_wave(w)
    assert _dip_turn(d) > 0.3
    assert _env(d, DIP_P) == "in"
    probs, claims, md, tru, edges = I.strict("slowfall", d, te, DIP_P, 0.0, 2)
    assert probs == [], probs[:3]

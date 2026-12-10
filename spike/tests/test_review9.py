# SPDX-License-Identifier: Apache-2.0
"""The ninth independent review's findings (27 Nov) as regression tests, each with a negative control
(the model switched back to the behaviour the review found, which must fail). Each test names the
review script it comes from (referee-handoff/.../reviews/review9/, not in the repository; the two
fuzz harnesses are copied here as r9_taint_fuzz.py and r9_mux_j_fuzz.py)."""

import random
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import asm_v1  # noqa: E402
from model_v1 import Model, M_SPAN  # noqa: E402

VERD = ["INDET", "PASS", "VIOL"]


def load(src, words=64, depth=2, model=Model):
    a = asm_v1.Assembler(60e6, words)
    img = a.image(a.assemble(src))
    md = model(words, depth)
    g = asm_v1.global_image({})
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    return md


def drain(md, out):
    v = md.verdict_pop()
    while v is not None:
        out.append(v)
        v = md.verdict_pop()


def switched(attr, value):
    """Context manager: Model.<attr> = value for the negative control."""
    class _S:
        def __enter__(self):
            self.old = getattr(Model, attr)
            setattr(Model, attr, value)

        def __exit__(self, *a):
            setattr(Model, attr, self.old)
    return _S()


# ------------------------------------------------------------------ F1: tnow after NOW - X >= 2^15 (t1_tnow_wrap.py)

T1_PROG = """
.bound 0, max, 100, 0ns, 0ns
.bound 1, min, 100, 0ns, 0ns
        trig CH0, fall
        tmon 1023, x16
        waits
        tsts 0, tfall
        resync
        rel
        mark
        ldrc LOOPS
l:      waitd 250
        loop l
        tsget X, 0, fall
        tnow Y
        judge 0
        judge 1
        halt
"""


def t1_run(loops):
    md = load(T1_PROG.replace("LOOPS", str(loops)))
    out = []
    for k in range(loops * 251 + 2000):
        md.step((0 if k >= 300 else 1) << 4, 0)
        drain(md, out)
        if md.state == "halted":
            break
    return [((v >> 4) & 15, VERD[v >> 14], v >> 13 & 1) for v in out]


@pytest.mark.parametrize("loops", [10, 100, 140, 200, 255])
def test_f1_tnow_long_wait_never_answers_the_short_side(loops):
    """Review 9 F1 (BLOCKER): CH0 falls once and stays low; the program judges fall -> NOW after
    2,500 .. 63,750 cycles. Every answer is max 100 VIOLATION / min 100 PASS (the level lasted that long):
    the NOW path uses edge_ts's LIVE stale bit of X's register (fresh: m = NOW - X < Q exact; stale:
    +M_SPAN, "at least 136 us"), never the capture's, and refuses m <= 0."""
    assert t1_run(loops) == [(0, "VIOL", 0), (1, "PASS", 0)]


def test_f1_negative_control_the_capture_stale_bit_wraps():
    """With the stale bit as of the capture (the 27 Nov model) NOW - X >= 2^15 wraps negative: max PASS /
    min VIOLATION on a level that lasted more than 35,000 cycles."""
    with switched("NOW_LIVE_STALE", False):
        got = t1_run(140)
    assert got == [(0, "PASS", 0), (1, "VIOL", 0)], got


# ------------------------------------------------------------------ F2: tags of a register never loaded (t2_reset_tags.py)

T2_NONE = """
.bound 0, min, 100, 0ns, 0ns
        trig CH0, fall
        tmon 1023, x16
        waits
        tsts 0, tfall
        resync
        judge 0
        judge 0, flag
        nop
        nop
        halt
"""
T2_Y_ONLY = """
.bound 0, min, 100, 0ns, 0ns
        trig CH0, any
        ldrc 2
l:      tmon 1023, x16
        waits
        rel
        loop l
        tmon 1023, x16
        waits
        tsts 0, tfall
        resync
        tsget Y, 0, last
        judge 0
        halt
"""


def t2_run(src, edges):
    md = load(src)
    out, lv = [], 1
    for k in range(3000):
        if k in edges:
            lv ^= 1
        md.step(lv << 4, 0)
        drain(md, out)
        if md.state == "halted":
            break
    return [(VERD[v >> 14], v >> 13 & 1, v >> 12 & 1) for v in out], (md.C, md.A)


def test_f2_a_register_never_loaded_since_run_is_flagged():
    """Review 9 F2 (MAJOR): a JUDGE from X / Y never loaded since RUN (no TSGET at all; or only Y, at the
    4th snapshot, whose 2-bit epoch is back to 0) is CAN'T TELL with FX / FY: the tags reset to F = 1.
    The flag JUDGE gives A = 1."""
    v, (c, a) = t2_run(T2_NONE, {400})
    assert v == [("INDET", 1, 1)] and (c, a) == (0, 1), (v, c, a)
    v, _ = t2_run(T2_Y_ONLY, {400, 600, 800, 1000})
    assert v == [("INDET", 1, 0)], v


def test_f2_negative_control_usable_reset_tags_give_verdicts():
    """(The Y-only case also needs F7's invalidation off: the 4th capture reuses epoch 0, X's reset epoch.)"""
    with switched("TAG_RESET_F", 0):
        v, (c, a) = t2_run(T2_NONE, {400})
        with switched("EPOCH_INVALIDATE", False):
            v2, _ = t2_run(T2_Y_ONLY, {400, 600, 800, 1000})
    assert v == [("VIOL", 0, 0)] and (c, a) == (0, 0)
    assert v2 == [("PASS", 0, 0)]


# ------------------------------------------------------------------ F3: SHORT for pre-RUN / early edges (t5, t6)

T5_PROG = """
.bound 0, min, 40, 0ns, 0ns
.tshort 0, SHORT
.tshort 1, SHORT
        trig CH0, fall
        tmon 1023, x16
        waits
        tsts 0, tfall
        resync
        mark
        waitd 30
        tsget X, 1, rise      ; CH1's last rise: latched during the RUN check (not SEEN), after a 10-cycle low level
        tsget Y, 0, fall      ; CH0's fall after the start: SEEN
        judge 0, flag
        nop
        nop
        halt
"""


def t5_run(ch1_edges, short=20):
    md = load(T5_PROG.replace("SHORT", str(short)))
    assert md.check_cycles == 8 + 64 + 39
    ch1 = 1
    for k in range(600):
        if k in ch1_edges:
            ch1 ^= 1
        md.step(((0 if k >= 130 else 1) << 4) | (ch1 << 5), 0)
        if md.state == "halted":
            break
    return md.C, md.A


def test_f3_an_edge_latched_during_the_run_check_uses_the_images_short():
    """Review 9 F3 (t5_short_prerun.py): SHORT is image configuration, in force during the RUN check, so
    a pre-RUN edge next to a 10-cycle level is tainted with the program's SHORT 20: the flag JUDGE's
    exact pre-RUN path answers CAN'T TELL (A). Control: a 40-cycle level: PASS. Negative control: the
    SHORT RUN used to set (5): the 10-cycle level is clean and the order test answers PASS from it."""
    assert t5_run({70, 80}) == (0, 1)
    assert t5_run({40, 80}) == (1, 0)
    assert t5_run({70, 80}, short=5) == (1, 0)


def _i2c_slow_src():
    import analog_i2c as I
    return I.BUSES["slow"]["src"]


def t6_run(runt_lo, runt_hi, rise_at, src):
    md = load(src, words=128, depth=2)
    out = []
    for k in range(rise_at + 600):
        sda = 0 if k >= 20 else 1
        scl = 1 if (k < 50 or runt_lo <= k < runt_hi or k >= rise_at) else 0
        md.step((sda << 4) | (scl << 5), 0)
        drain(md, out)
    return [((v >> 4) & 15, VERD[v >> 14], v >> 13 & 1, v >> 12 & 1, v >> 10 & 1) for v in out], md.check_cycles


@pytest.mark.parametrize("lo", [164, 166, 168, 170, 176, 186])
def test_f3_runt_right_after_the_start_is_tainted_with_the_images_short(lo):
    """Review 9 F3 (BLOCKER, t6_runt_before_tshort.py): the I2C referee on the slow bus, RUN in the middle
    of traffic (START at 20, SCL falls at 50), an SCL high runt the pads see for 10 cycles (single turn,
    inside E3) whose fall is latched in the first cycles of execution (start_core at cycle 174 here), the
    real SCL rise at 236 (a legal 3.1 us low period). With SHORT image configuration (SCL_SHORT 20 from
    the first cycle) the runt is tainted: no VIOLATION. (Until 27 Nov `tshort` ran as the program's 8th
    instruction, after RUN had set 5: a tLOW VIOLATION, unflagged.)"""
    got, cc = t6_run(lo, lo + 10, 236, _i2c_slow_src())
    assert cc == 8 + 128 + 39
    assert not any(v == "VIOL" for b, v, fx, fy, p in got), got


def test_f3_negative_control_short_5_gives_the_wrong_violation():
    """The same wave with the threshold RUN used to set (no `.tshort`: 5 cycles) gives the review's
    unflagged tLOW VIOLATION on the legal low period for at least one placement."""
    import test_ref_i2c as R
    src = R.no_tshort(_i2c_slow_src())
    bad = [lo for lo in (164, 166, 168, 170) if any(b == 3 and v == "VIOL" and not fx and not fy
                                                   for b, v, fx, fy, p in t6_run(lo, lo + 10, 236, src)[0])]
    assert bad, "the 5-cycle threshold must give the wrong tLOW VIOLATION"


# ------------------------------------------------------------------ F5 (report: TWIN at RUN): t8_twin_after_trig.py

def t8_w(sda_edge_at, scl_rise_at, src):
    md = load(src, words=128, depth=2)
    ws = []
    for k in range(scl_rise_at + 40):
        scl = 0 if 40 <= k < scl_rise_at else 1
        sda = 1 if k < 20 else (0 if k < sda_edge_at else 1)
        md.step((sda << 4) | (scl << 5), 0)
        if md.snap is not None and md.snap["trig"] == {(1, 0)}:
            ws.append(md.snap["pend"]["close"])
    return (ws[:1] or [None])[0]


@pytest.mark.parametrize("rise", [176, 177, 178, 206])
def test_f5_twin_is_in_force_from_the_first_cycle(rise):
    """Review 9 (t8_twin_after_trig.py): an SDA rise 4 cycles before an SCL rise (inside SCL_RISE_W = 10)
    gets W = 1 for the first SCL rise the trigger can take (2-3 cycles after start_core, cycle 174)
    too: TWIN is image configuration. (Until 27 Nov RUN set TWIN to 0 and the program's `twin` lines
    came after `trig`: W = 0 there.)"""
    assert t8_w(rise - 4, rise, _i2c_slow_src()) == 1


def test_f5_negative_control_no_windows_no_w():
    src = _i2c_slow_src()
    bad = "\n".join(ln for ln in src.split("\n") if not ln.startswith(".twin"))
    assert bad != src
    assert t8_w(173, 177, bad) == 0


# ------------------------------------------------------------------ F7: the 2-bit epoch reused (t10, t10b)

T10_PROG = """
.bound 0, min, 100, 0ns, 0ns
        trig CH0, any
        tmon 1023, x16
w1:     waits
        jt   w1
        tsts 0, level
        resync
        tsget REG1, 0, last   ; event 1
        rel
        ldrc 2
skip:   tmon 1023, x16
w2:     waits
        jt   w2
        rel                   ; events 2, 3, 4: consumed, not read
        loop skip
        tmon 1023, x16
w5:     waits
        jt   w5
        tsts 0, level
        resync
        tsget REG5, CH5, E5   ; event 5: the same 2-bit epoch as event 1
        mark
        waitd 40
        judge 0, raw
        halt
"""


def t10_run(depth, m_case, t5=12000):
    if m_case:   # Y = CH0 at event 1 (young), X = CH1's rise at event 5 (latched 150 cycles AFTER event 1, stale)
        src = T10_PROG.replace("REG1", "Y").replace("REG5", "X").replace("CH5", "1").replace("E5", "rise")
        evs, end = {300, 2000, 3000, 4000, 2000 + (1 << 14) + 500}, 2000 + (1 << 14) + 900
    else:        # X at event 1, Y at event 5 `t5` cycles later
        src = T10_PROG.replace("REG1", "X").replace("REG5", "Y").replace("CH5", "0").replace("E5", "last")
        evs, end = {300, 2000, 3000, 4000, t5}, t5 + 400
    md = load(src, depth=depth)
    ch0, ch1, out = 1, 0, []
    for k in range(end):
        if k in evs:
            ch0 ^= 1
        if k == 450:
            ch1 = 1
        md.step((ch0 << 4) | (ch1 << 5), 0)
        drain(md, out)
        if md.state == "halted":
            break
    hdr, raw = out[0], out[1]
    return VERD[hdr >> 14], hdr >> 13 & 1 | hdr >> 12 & 1 | hdr >> 11 & 1, raw - 65536 if raw & 0x8000 else raw


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_f7_a_tag_whose_epoch_is_reused_is_invalid(depth):
    """Review 9 F7 (BLOCKER): a timestamp kept from event 1 and one read at event 5 share the 2-bit
    epoch. When event 5's capture reuses the epoch, the older tag is invalidated (F = 1): CAN'T TELL,
    flagged, for the M case (t10_epoch_wrap_m.py: Y young at event 1, X stale at event 5, Y truly 150
    cycles BEFORE X) and the exact case (t10b_epoch_wrap_exact.py: 39,700 cycles apart)."""
    for m_case, t5 in ((True, 0), (False, 40000), (False, 12000)):
        v, flagged, raw = t10_run(depth, m_case, t5)
        assert v == "INDET" and flagged, (m_case, t5, v, raw)


@pytest.mark.parametrize("depth", [1, 2, 4])
def test_f7_negative_control_without_the_invalidation(depth):
    """Without it: M PASS "Y - X >= 8192" when Y - X = -150, and a min-100 VIOLATION on 39,700 cycles."""
    with switched("EPOCH_INVALIDATE", False):
        assert t10_run(depth, True) == ("PASS", 0, M_SPAN)
        v, flagged, raw = t10_run(depth, False, 40000)
    assert v == "VIOL" and not flagged and raw < 0


# ------------------------------------------------------------------ F6: REL and the released head (lockstep case)

def test_f6_tsget_after_rel_reads_the_released_head():
    """Review 9 F6 (MAJOR): after REL empties the queue, TSGET / TSTS keep reading the popped snapshot
    (its timestamps, epoch, valid, and its SHB / OPEN, which later edges still close) until the next
    snapshot becomes the head; S = 0, and RESYNC cannot clear the poison then (it needs S). The tnow
    programs depend on it (spi_referee.s csl, uart_referee.s tmo_)."""
    src = """
.bound 0, min, 5, 0ns, 0ns
        trig CH0, fall
        tmon 1023, x16
        waits
        tsts 0, tfall
        resync
        rel                  ; the queue is empty now: the head is released
        mark
        waitd 60             ; CH0 rises in this time (not a trigger: no new snapshot)
        tsget X, 0, fall     ; from the released head
        tsget Y, 0, fall
        tsts 0, level
        desync
        resync               ; S = 0: no effect, the poison stays
        judge 0
        halt
"""
    md = load(src)
    out = []
    for k in range(600):
        md.step((0 if 300 <= k < 330 else 1) << 4, 0)
        drain(md, out)
        if md.state == "halted":
            break
    assert md.S == 0 and md.valid == 1
    assert md.tag["X"][0] == 0 and md.tag["X"][3][0:2] == (0, 1)
    assert md.tag["X"][5][1] == 0  # OPEN closed by the rise that came after the capture
    assert md.C == 0               # TSTS level of the released head: CH0 low as captured
    assert out and out[0] >> 10 & 1  # poisoned: RESYNC without a held snapshot did nothing


# ------------------------------------------------------------------ the two fuzz harnesses (t4, t9)

def test_t4_taint_hardware_form_equals_the_level_definition_fuzz():
    """review9/t4_taint_fuzz.py (const mode; SHORT is image configuration, so it is constant for a run):
    random programs (waits, rel, rel-then-tsget of the released head, tsget / tsts / judge / waitd), 4
    channels with bursty levels, SHORT in {0, 1, 5, 7, 20, 37, 61, 62, random}, depths 1 / 2 / 4, edges
    before and during the RUN check: the hardware form of the taint equals the from-scratch level
    definition at every JUDGE. Negative control: the 27 Nov bug (the released head not closed) differs."""
    import r9_taint_fuzz as F
    cmp = diff = 0
    for i in range(40):
        md, S, depth, src = F.run(2000 + i, "const")
        cmp += md.ncmp
        diff += len(md.diffs)
    assert cmp > 20000 and diff == 0, (cmp, diff)
    with switched("CLOSE_HELD", False):
        bad = sum(len(F.run(2000 + i, "const")[0].diffs) for i in range(40))
    assert bad > 0


def test_t9_order_tests_across_mux_changes_fuzz():
    """review9/t9_mux_j_fuzz.py: flag JUDGEs across RUNs with judge-channel mux changes (12 sources, mux
    written in the same gap as RUN or before it, re-RUN, edges during the RUN check, bounds 1-300 incl.
    62 / 63 / 64 / 66, depths 1 / 2 / 4): every J answer is right against the CURRENT source's true last
    edges. Negative control: the order test taking a not-SEEN end as exact (SEEN rule off) is wrong."""
    import r9_mux_j_fuzz as F
    tot = bad = 0
    for i in range(30):
        n, probs, _ = F.run(1000 + i)
        tot += n
        bad += bool(probs)
    assert tot > 2000 and bad == 0, (tot, bad)
    with switched("SEEN_RULE", False):
        wrong = sum(bool(F.run(1000 + i)[1]) for i in range(30))
    assert wrong > 0

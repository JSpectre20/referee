# SPDX-License-Identifier: Apache-2.0
"""Core checks of the ISA v1 candidates in the spike's assembler and model.

These test the mechanisms themselves against independent references (a textbook CRC, a
brute-force search over true intervals). They are NOT "real programs" for the two-program
rule in spike/README.md: only firmware in spike/firmware/ that passes a bus-level test counts.
"""

import math
import random
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import asm_v1  # noqa: E402
import gen  # noqa: E402
import model_v1  # noqa: E402
from model_v1 import Model, verdict_rule  # noqa: E402

T = asm_v1.T


def test_generated_tables_are_up_to_date():
    assert (HERE.parent / "isa_tables_v1.py").read_text() == gen.build()


def test_encode_decode_round_trip():
    rng = random.Random(1)
    for mnemonic, spec in T.INSTR.items():
        for _ in range(50):
            vals = {f: rng.randrange(1 << (T.FIELDS[f][0] - T.FIELDS[f][1] + 1)) for f, _ in spec["operands"]}
            assert asm_v1.decode_word(asm_v1.encode_word(mnemonic, vals)) == (mnemonic, vals)


def test_branches_reach_128_words_and_all_14_conditions():
    a = asm_v1.Assembler(60e6)
    for name, code in T.ENUMS["c"].items():
        (w,) = a.assemble(f"br {name}, 127")
        assert asm_v1.decode_word(w) == ("br", {"c": code, "pa": 127})  # (post-tag diff 4: BR's field is pa)


# ---------------------------------------------------------------- C2: CRC / parity

def crc15_can(bits):
    """CAN 2.0 CRC-15, straight from the standard's pseudo-code."""
    crc = 0
    for b in bits:
        nxt = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= 0x4599
    return crc


def crc8(bits, poly):
    crc = 0
    for b in bits:
        top = (crc >> 7) & 1
        crc = (crc << 1) & 0xFF
        if top ^ b:
            crc ^= poly
    return crc


def test_crc_register_matches_textbook_crcs():
    rng = random.Random(2)
    for _ in range(200):
        bits = [rng.randrange(2) for _ in range(rng.randrange(1, 90))]
        md = Model()
        md.POLY = 0x4599 << 1  # CRC-15, left-aligned
        for b in bits:
            md._feed(b)
        assert md.L >> 1 == crc15_can(bits) and md.L & 1 == 0
        # appending the CRC itself, MSB first, leaves zero (how a receiver checks: flag Z)
        for k in range(14, -1, -1):
            md._feed((crc15_can(bits) >> k) & 1)
        assert md.L == 0
        for poly in (0x07, 0x31):  # SMBus PEC; Dallas 1-Wire (bits in wire order)
            md = Model()
            md.POLY = poly << 8
            for b in bits:
                md._feed(b)
            assert md.L >> 8 == crc8(bits, poly) and md.L & 0xFF == 0


def test_parity_is_a_one_bit_crc():
    rng = random.Random(3)
    for _ in range(100):
        bits = [rng.randrange(2) for _ in range(8)]
        md = Model()
        md.POLY = 0x8000
        for b in bits:
            md._feed(b)
        assert md.L == (sum(bits) & 1) << 15  # top bit = even-parity bit; `sho p, crc` sends it


# ---------------------------------------------------------------- C3: stuffing

def can_stuff(bits):
    out, run, last = [], 0, None
    for b in bits:
        out.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            out.append(1 - b)
            last, run = 1 - b, 1
    return out


def test_can_stuffing_rule_matches_reference():
    rng = random.Random(4)
    for _ in range(300):
        bits = [rng.randrange(2) if rng.random() < 0.5 else 0 for _ in range(rng.randrange(1, 80))]
        md = Model()
        md.st, md.tap = T.ENUMS["st"]["can"], T.ENUMS["tap"]["sho"]
        out = []
        for b in bits:
            md._run(b)
            out.append(b)
            if md._stuff_due():  # what `ju` sees; firmware then issues `sho p, stuff`
                s = 1 - md.lastbit
                md._run_restart(s)
                out.append(s)
        assert out == can_stuff(bits)


# ---------------------------------------------------------------- D: guard band

def test_guarded_verdict_is_sound_by_brute_force():
    """For random bounds and guards: whenever the rule says PASS or VIOLATION, every spec-defined
    interval consistent with the measurement agrees. Model of the physics, in 1/16 cycle:
    the pad interval T_pad satisfies |m - T_pad| < 2 cycles (proved for v0.3), and the
    spec-defined interval T_s satisfies T_pad - g_plus <= T_s <= T_pad + g_minus."""
    rng = random.Random(5)
    seen = set()
    for _ in range(3000):
        clock = rng.choice([60e6, 48e6])
        n_ns = rng.choice([0, 100, 600, 900, 1300])
        gm_ns, gp_ns = rng.choice([0, 30, 120]), rng.choice([0, 30, 300])
        kind = rng.choice(["min", "max"])
        a = asm_v1.Assembler(clock)
        a.assemble(f".bound 0, {kind}, {n_ns}ns, {gm_ns}ns, {gp_ns}ns\n nop")
        n_lo, width, is_max = a.bounds[0]
        if n_lo & 0x80000:
            n_lo -= 1 << 20
        cyc = Fraction(clock) / 10**9 * 16  # 1/16 cycles per ns
        N, gm, gp = n_ns * cyc, gm_ns * cyc, gp_ns * cyc
        for m in range(-6, 110):
            v = verdict_rule(m, n_lo, width, is_max, 0)
            seen.add((kind, v))
            if v == "INDET":
                continue
            # extreme pad intervals consistent with m (open interval, so stay strictly inside),
            # and the extreme spec intervals consistent with each
            eps = Fraction(1, 1000)
            for t_pad in (m * 16 - 32 + eps, m * 16 + 32 - eps):
                for t_s in (t_pad - gp, t_pad + gm):
                    meets = t_s >= N if kind == "min" else t_s <= N
                    assert meets == (v == "PASS"), (clock, kind, n_ns, gm_ns, gp_ns, m, v, float(t_s), float(N))
    assert len(seen) == 6  # every verdict reached for both kinds


def test_guard_band_rounding_never_shrinks_the_band():
    """Direct check of the assembler's rounding on a fine grid (the brute-force test above would
    not notice n_lo + width rounded DOWN when N + g_plus sits just above a 1/16-cycle step)."""
    rng = random.Random(6)
    for _ in range(4000):
        clock = rng.choice([60e6, 48e6, 40e6])
        n_ns, gm_ns, gp_ns = rng.uniform(0, 2000), rng.uniform(0, 300), rng.uniform(0, 300)
        a = asm_v1.Assembler(clock)
        a.assemble(f".bound 0, min, {n_ns:.3f}ns, {gm_ns:.3f}ns, {gp_ns:.3f}ns\n nop")
        n_lo, width, _ = a.bounds[0]
        n_lo -= (1 << 20) if n_lo & 0x80000 else 0
        cyc = Fraction(clock) / 10**9 * 16
        N, gm, gp = (Fraction(f"{x:.3f}") * cyc for x in (n_ns, gm_ns, gp_ns))
        assert n_lo <= N - gm < n_lo + 1 and n_lo + width - 1 < N + gp <= n_lo + width


def test_guard_band_too_wide_is_refused_not_clipped():
    a = asm_v1.Assembler(60e6)
    try:
        a.assemble(".bound 0, min, 600ns, 600ns, 600ns\n nop")  # 72 cycles wide > 63.9
    except asm_v1.AsmError as e:
        assert "Refused" in str(e)
    else:
        raise AssertionError("a guard band wider than the field must be refused")


def test_negative_n_lo_survives_the_image():
    """tHD;DAT min = 0 ns with a guard needs a negative n_lo; the model must read it back signed."""
    a = asm_v1.Assembler(60e6)
    img = a.image(a.assemble(".bound 3, min, 0ns, 50ns\n nop"))
    w_hi, w_lo = img[asm_v1.PROGRAM_WORDS + 6], img[asm_v1.PROGRAM_WORDS + 7]
    n_lo = (w_hi << 4) | (w_lo >> 12)
    assert n_lo & 0x80000 and n_lo - (1 << 20) == -48 and w_lo & 0x3FF == 96


# ---------------------------------------------------------------- review findings (13 Nov)

def test_bsc_off_assembles():
    """YAML 1.1 reads a bare `off` as False; the enum key is quoted in isa_v1.yaml."""
    a = asm_v1.Assembler(60e6)
    (w,) = a.assemble("bsc off")
    assert asm_v1.decode_word(w) == ("bsc", {"tap": 0, "init": 0, "st": 0, "inv": 0})


def run_program(src, cycles_before=300, words=64, depth=2, pins=None, gword=0):  # depth 2: the design (owner, 18 Nov)
    a = asm_v1.Assembler(60e6)
    img = a.image(a.assemble(src), size=words)
    md = Model(words, depth)
    g = asm_v1.global_image(pins or {}, g=gword)
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    for _ in range(cycles_before):
        md.step(0, 0)
    assert md.ran and not md.crc_fail  # the RUN check passed (the program may already have halted)
    return md


def serial_crc(bits, poly, width, init):
    crc = init
    for b in bits:
        top = (crc >> (width - 1)) & 1
        crc = (crc << 1) & ((1 << width) - 1)
        if top ^ b:
            crc ^= poly
    return crc


def test_init_ones_is_right_for_crcs_narrower_than_16_bits():
    rng = random.Random(7)
    for poly, width in ((0x1021, 16), (0x1D, 8), (0x05, 5)):
        left = (poly << (16 - width)) & 0xFFFF
        md = run_program(f"crcp {left & 0xFF}\n crcp {left >> 8}, hi\n bsc sho, ones\n halt", 320)
        assert md.L == ((1 << width) - 1) << (16 - width)
        for _ in range(50):
            bits = [rng.randrange(2) for _ in range(rng.randrange(1, 60))]
            md.L = ((1 << width) - 1) << (16 - width)
            for b in bits:
                md._feed(b)
            assert md.L >> (16 - width) == serial_crc(bits, poly, width, (1 << width) - 1)
            assert md.L & ((1 << (16 - width)) - 1) == 0


def test_trig_rejects_a_v03_channel_number_and_repeated_operands():
    for src, word in (("trig 1, rise", "mask"), ("bsc sho, zeros, ones", "repeats")):
        try:
            asm_v1.Assembler(60e6).assemble(src)
        except asm_v1.AsmError as e:
            assert word in str(e)
        else:
            raise AssertionError(f"{src!r} must be refused")


def tsts_after(wave, test):
    """Run `trig CH0|CH1, any; waits; <test>; halt` over a (ui_in per cycle) wave -> (C, A)."""
    md = run_program(f"trig CH0|CH1, any\n tmon 1023, x16\n waits\n {test}\n halt")
    for ui in wave + [wave[-1]] * 20:
        md.step(ui, 0)
    assert md.state == "halted" and md.T == 0
    return md.C, md.A


def test_tsts_reports_ambiguity_when_edges_are_too_close_to_order():
    ch0, ch1 = 1 << 4, 1 << 5
    alone = [0] * 10 + [ch0] * 30                       # CH0 rises alone
    assert tsts_after(alone, "tsts 0, trise") == (1, 0)
    assert tsts_after(alone, "tsts 1, level") == (0, 0)
    assert tsts_after(alone, "tsts 0, level") == (1, 0)  # its own trigger edge: the level after it
    adjacent = [0] * 10 + [ch0] + [ch0 | ch1] * 30      # CH1 rises one cycle later: order unknown
    assert tsts_after(adjacent, "tsts 0, trise") == (1, 1)
    assert tsts_after(adjacent, "tsts 1, level")[1] == 1
    together = [0] * 10 + [ch0 | ch1] * 30              # both in one cycle
    assert tsts_after(together, "tsts 0, trise") == (1, 1)
    assert tsts_after(together, "tsts 1, level")[1] == 1
    apart = [0] * 10 + [ch0] * 8 + [ch0 | ch1] * 30     # 8 cycles apart: the second is a lost trigger, no ambiguity
    assert tsts_after(apart, "tsts 0, trise") == (1, 0)
    assert tsts_after(apart, "tsts 1, level") == (0, 0)


# ---------------------------------------------------------------- P: poison, resync, desync

def verdict_headers(md):
    out = []
    while True:
        v = md.verdict_pop()
        if v is None:
            return out
        out.append(v)


def test_poison_forces_cant_tell_until_a_resync_that_holds_a_clean_snapshot():
    """Event 1 is being handled when another trigger arrives and is lost. A resync during event 1
    must NOT clear the poison (the lost event came after the one the program is vouching for);
    a JUDGE then answers INDETERMINATE with header bit 10 set and counts as poisoned. A resync
    while holding the next, clean event clears it."""
    src = """
.bound 0, max, 10us
        trig CH0, rise
        tmon 1023, x16
        waits                ; event 1
        mark
        waitd 40             ; still handling it when the next rise arrives: lost
        resync               ; no effect: an event was lost during this one
        tsget X, 0, fall
        tsget Y, 0, rise
        judge 0              ; poisoned
        rel
        tmon 1023, x16
        waits                ; the next event, nothing lost since
        tsget X, 0, fall
        tsget Y, 0, rise
        resync               ; clears the poison (it has read the snapshot it vouches for)
        judge 0              ; a real verdict again
        halt
"""
    md = run_program(src, depth=1)  # depth 1 (v0.3): the second event finds the only slot taken
    ch0 = 1 << 4
    wave = [0] * 10 + [ch0] * 10 + [0] * 10 + [ch0] * 10 + [0] * 90 + [ch0] * 60
    for ui in wave:
        md.step(ui, 0)
    assert md.state == "halted" and md.lost == 1
    first, second = verdict_headers(md)
    assert first >> 14 == 0 and first >> 10 & 1 == 1      # INDETERMINATE, poisoned
    assert second >> 14 == 1 and second >> 10 & 1 == 0    # PASS (90 cycles low < 10 us), not poisoned
    assert md.stats[0][:3] == [1, 0, 0] and md.stats[0][5] == 1


def test_resync_without_a_snapshot_and_desync():
    md = run_program("resync\n halt")                      # RUN starts poisoned; no snapshot held:
    assert md.poison == 1                                  # resync has no effect
    md = run_program("trig CH0, rise\n tmon 1023, x16\n waits\n resync\n halt")
    for ui in [0] * 10 + [1 << 4] * 30:
        md.step(ui, 0)
    assert md.state == "halted" and md.poison == 1        # a snapshot it has not read: no effect
    md = run_program("trig CH0, rise\n desync\n tmon 1023, x16\n waits\n tsts 0, trise\n resync\n halt")
    for ui in [0] * 10 + [1 << 4] * 30:
        md.step(ui, 0)
    assert md.state == "halted" and md.poison == 0        # holding a clean event: cleared


# ---------------------------------------------------------------- K: level-qualified trigger

def test_trigq_triggers_only_while_the_qualifying_channel_is_at_its_level():
    src = "trig CH2, rise\n trigq CH0, any, 1, 1\n tmon 1023, x16\n waits\n halt"
    ch0, ch1 = 1 << 4, 1 << 5
    md = run_program(src)                                  # CH1 low: a CH0 edge is not an event
    for ui in [0] * 10 + [ch0] * 60:
        md.step(ui, 0)
    assert md.state == "running" and md.S == 0 and md.lost == 0
    for ui in [ch0 | ch1] * 20 + [ch1] * 30:               # CH1 high (its own rise is not armed): CH0's fall is
        md.step(ui, 0)
    assert md.state == "halted" and md.T == 0 and md.snap["trig"] == {(0, 1)}


# ---------------------------------------------------------------- Q: snapshot queue, gap, folded hits

QPROG = """
.bound 0, max, 10us
        trig CH0, rise
        ldrc 1
loop:   tmon 1023, x16
        waits
        jt   loop
        tsget X, 0, fall
        tsget Y, 0, rise
        loop once            ; only the first event resyncs
        jmp  j
once:   resync
j:      mark
        waitd 40             ; a slow handler: the next rise arrives while this snapshot is held
        judge 0
        rel
        jmp  loop
"""


def q_run(depth):
    a = asm_v1.Assembler(60e6)
    img = a.image(a.assemble(QPROG), size=64)
    md = Model(64, depth)
    g = asm_v1.global_image({})
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    for _ in range(300):
        md.step(0, 0)
    ch0 = 1 << 4
    for ui in [0] * 10 + [ch0] * 10 + [0] * 10 + [ch0] * 10 + [0] * 90 + [ch0] * 200:
        md.step(ui, 0)
    return md, verdict_headers(md)


def test_queue_depth_2_keeps_the_event_that_depth_1_loses_and_a_gap_poisons():
    md, hdrs = q_run(1)
    # depth 1: the second rise finds the only slot taken: lost. The third event's snapshot has a
    # gap before it, so it poisons the referee (this program resyncs only once).
    assert md.lost == 1 and [h >> 10 & 1 for h in hdrs] == [0, 1]
    md, hdrs = q_run(2)
    # depth 2: the second rise waits in the queue; nothing is lost, nothing is poisoned
    assert md.lost == 0 and [h >> 10 & 1 for h in hdrs] == [0, 0, 0]
    assert [h >> 14 for h in hdrs] == [0, 1, 1]  # first: no fall yet (stale -> INDETERMINATE); then two PASSes


def test_an_edge_one_cycle_after_the_trigger_is_in_the_snapshot_not_lost():
    ch0, ch1 = 1 << 4, 1 << 5
    md = run_program("trig CH0|CH1, any\n tmon 1023, x16\n waits\n tsts 1, level\n halt")
    for ui in [0] * 10 + [ch0] + [ch0 | ch1] * 30:   # CH1 rises one cycle after CH0
        md.step(ui, 0)
    assert md.state == "halted" and md.lost == 0
    assert md.C == 1 and md.A == 1                   # CH1's new level is in the snapshot, marked ambiguous
    assert md.snap["trig"] == {(0, 0)} and md.snap["ord"][1][0] == 1 and len(md.snapq) == 1


# ---------------------------------------------------------------- P at depth 4: REL clears the read mark

EPOCH_PROG = """
        trig CH0, rise
        mark
        waitd 300            ; four rises arrive meanwhile and fill the queue (depth 4)
        tsts 0, trise        ; read the head (epoch 1)
        rel
        rel
        rel
        rel                  ; four pops without a read: the queue is empty
        tmon 1023, x16
        waits                ; the fifth rise: epoch 5 = 1 (mod 4), never read
        resync               ; must NOT clear the poison (RUN starts poisoned)
        halt
"""


def epoch_run(rel_clears):
    old = Model.REL_CLEARS_READ
    Model.REL_CLEARS_READ = rel_clears
    try:
        md = run_program(EPOCH_PROG, depth=4)
        ch0 = 1 << 4
        for ui in ([0] * 10 + [ch0] * 10) * 4 + [0] * 230 + [ch0] * 60:
            md.step(ui, 0)
    finally:
        Model.REL_CLEARS_READ = old
    assert md.state == "halted" and md.lost == 0 and md.epoch == 1  # the fifth capture wrapped to epoch 1
    return md


def test_rel_clears_the_read_mark_so_resync_cannot_vouch_for_an_unread_snapshot():
    """Owner, 17 Nov: the 2-bit epoch hazard is fixed in hardware. At depth 4 a program that reads
    the head and then pops four snapshots without reading reaches a head with the epoch it last
    read; RESYNC must not clear the poison for it."""
    assert epoch_run(True).poison == 1


def test_negative_control_without_the_rel_clear_resync_vouches_for_an_unread_snapshot():
    assert epoch_run(False).poison == 0


# ---------------------------------------------------------------- J: judge b, flag

J_PROG = """
.bound 0, min, 10us
.bound 1, min, 0ns
        trig CH0, fall
        tmon 1023, x16
        waits
        tsget X, 0, rise
        tsget Y, 0, fall
        resync               ; (RUN starts poisoned)
        tsts 0, tfall        ; C = 1, A = 0
        judge B, flag
        jc   one             ; the instruction right after: still the OLD C (1)
        halt
one:    jc   pass_           ; two after: the JUDGE's C (PASS)
        ja   indet           ; ... and its A (CAN'T TELL)
        halt                 ; VIOLATION: C = 0, A = 0
pass_:  halt
indet:  halt
"""


def j_run(bound, fall_to_rise):
    md = run_program(J_PROG.replace("judge B", f"judge {bound}"))
    ch0 = 1 << 4
    for ui in [ch0] * fall_to_rise + [0] * 60:  # high for that many cycles, then the falling trigger
        md.step(ui, 0)
    assert md.state == "halted"
    return md


def test_judge_flag_sets_c_and_a_two_instructions_later_with_no_push_and_no_stats():
    a = asm_v1.Assembler(60e6)
    a.assemble(J_PROG.replace("judge B", "judge 0"))
    lab = a.names
    md = j_run(0, 30)                         # 30 cycles high < 10 us: VIOLATION
    assert md.pc == lab["one"] + 2 and (md.C, md.A) == (0, 0)
    md = j_run(1, 30)                         # 30 cycles > 0 ns: PASS
    assert md.pc == lab["pass_"] and md.C == 1
    md = j_run(1, 1)                          # 1 cycle against 0 ns: within u, CAN'T TELL
    assert md.pc == lab["indet"] and md.A == 1
    for md in (j_run(0, 30), j_run(1, 30)):
        assert md.verdict_pop() is None and md.stats[0][:3] == [0, 0, 0] and md.stats[1][:3] == [0, 0, 0]


# ---------------------------------------------------------------- D: guard derived from the .bus declaration

THRESHOLDS = [(0.3, 0.7), (0.242, 0.606), (0.2, 0.8), (0.45, 0.55)]   # (vil, vih) fractions of the supply


def _crossing(level, rise, shape, T):
    """Time (ns) at which a single edge, starting at 0 V (rise) or the supply (fall) at t = 0, crosses
    `level`; found by stepping the waveform, NOT by inverting a formula (independent of the
    assembler's edge_offsets). shape: lin (a ramp whose 30%-70% time is T) or exp (an RC edge whose
    30%-70% time is T). T = 0: a step."""
    if T == 0:
        return 0.0
    tau = T / math.log(7 / 3)

    def done(t):  # has the waveform crossed `level` by time t?
        v = min(1.0, 0.4 * t / T) if shape == "lin" else 1 - math.exp(-t / tau)  # fraction of the swing
        return v >= (level if rise else 1 - level)

    lo, hi = 0.0, 50 * T  # bisection on the waveform itself
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if done(mid) else (mid, hi)
    return hi


def _bus_trial(rng, derived=True, asm_cls=None, physics_vil_vih=None):
    """One random bus, bound and physical edge pair -> (kind, verdict, spec interval ns, N ns) or None.

    The physics, independently of the assembler's formulas: each end is an edge of a declared line,
    in one direction of its set, with a true 30%-70% transition time anywhere in [0, declared] and a
    true shape (an rc line: exponential; a scope line: linear or exponential); its spec time is the
    crossing of the end's level (any: of some level between the two); the pad sees it where the pad
    threshold, anywhere in [vil, vih], is crossed, plus a delay in [0, skew]; the chip's clock is off
    by up to ppm; the measured m is within 2 cycles of the pad interval. physics_vil_vih: the true
    threshold range, when it differs from the declared one (a negative control)."""
    clock = rng.choice([60e6, 48e6, 40e6])
    ppm, skew = rng.choice([0, 50, 5000]), rng.choice([0, 3, 10, 40])
    vil, vih = rng.choice(THRESHOLDS)
    lines = {}
    src = [f".bus ppm {ppm}, skew {skew}ns, vil {vil}, vih {vih}"]
    for k, nm in enumerate(("A", "B")):
        tr = rng.choice([0, 20, 120, 300])
        tf = rng.choice([0, 10, 60])
        rc = rng.random() < 0.5
        rise = f"rise rc {tr * 10} 1e-10" if rc else f"rise scope {tr}ns"
        src.append(f".line {nm}, {k}, {rise}, fall scope {tf}ns")
        lines[nm] = {"rise": (tr * 10 * 1e-10 * 0.8473 * 1e9 if rc else tr, ("exp",) if rc else ("lin", "exp")),
                     "fall": (tf, ("lin", "exp"))}
    ends = []
    for _ in range(2):
        nm, d, lv = rng.choice("AB"), rng.choice(["rise", "fall", "any"]), rng.choice(["first", "last", "30", "70", "any"])
        ends.append((nm, d, lv))
    kind, n_ns = rng.choice(["min", "max"]), rng.choice([0, 100, 600, 1300, 40000])
    a = (asm_cls or asm_v1.Assembler)(clock)
    if derived:
        src.append(f".bound 0, {kind}, {n_ns}ns, {' '.join(ends[0])}, {' '.join(ends[1])}")
    else:
        src.append(f".bound 0, {kind}, {n_ns}ns")
    try:
        a.assemble("\n".join(src) + "\n nop")
    except asm_v1.AsmError as e:  # a guard wider than the field is refused (tested elsewhere)
        assert "too wide" in str(e)
        return None
    n_lo, width, is_max = a.bounds[0]
    n_lo -= (1 << 20) if n_lo & 0x80000 else 0
    pv = physics_vil_vih or (vil, vih)

    def edge(nm, d, lv):
        d = rng.choice(["rise", "fall"]) if d == "any" else d
        Tdecl, shapes = lines[nm][d]
        T = Tdecl * rng.choice([1, 1, rng.random()])
        shape = rng.choice(shapes)
        rise = d == "rise"
        if lv in ("30", "70"):
            lv = "first" if (lv == "30") == rise else "last"
        first, last = (0.3, 0.7) if rise else (0.7, 0.3)
        spec_level = {"first": first, "last": last, "any": rng.uniform(0.3, 0.7)}[lv]
        pad_level = rng.choice([pv[0], pv[1], rng.uniform(*pv)])
        spec = _crossing(spec_level, rise, shape, T)
        pad = _crossing(pad_level, rise, shape, T) + rng.choice([0, skew, rng.uniform(0, skew)])
        return spec, pad

    s_spec, s_pad = edge(*ends[0])
    e_spec, e_pad = edge(*ends[1])
    t_spec = n_ns + rng.choice([rng.uniform(-400, 400), rng.uniform(-250, 250) * rng.random() ** 3])  # near the bound
    off = t_spec - (e_spec - s_spec)              # place the end edge to give that interval
    t_pad = (e_pad + off) - s_pad                 # ns, real time
    eps = rng.choice([-1, 1, rng.uniform(-1, 1)]) * ppm * 1e-6
    t_cyc = t_pad * 1e-9 * clock * (1 + eps)      # what the chip's counter spans
    cand = [c for c in range(int(t_cyc) - 3, int(t_cyc) + 4) if abs(c - t_cyc) < 2]
    m = rng.choice([min(cand), max(cand), rng.choice(cand)])  # the extremes the +-2 cycle bound allows
    v = verdict_rule(m, n_lo, width, is_max, 0)
    return kind, v, t_spec, n_ns


def _wrong(rng, trials, **kw):
    wrong, seen = 0, set()
    for _ in range(trials):
        r = _bus_trial(rng, **kw)
        if r is None:
            continue
        kind, v, t_spec, n = r
        seen.add(v)
        if v != "INDET":
            wrong += (t_spec >= n if kind == "min" else t_spec <= n) != (v == "PASS")
    return wrong, seen


def test_guard_derived_from_the_bus_declaration_is_sound():
    """Brute force: no PASS or VIOLATION contradicts the spec-level interval, for random buses (pad
    thresholds inside AND outside the 30%-70% levels, linear and RC edges), interval ends and edges,
    with the guard the assembler derives from .bus / .line."""
    wrong, seen = _wrong(random.Random(8), 12000)
    assert wrong == 0
    assert seen == {"PASS", "VIOL", "INDET"}


def test_negative_control_guard_zero_on_the_same_buses_is_unsound():
    wrong, _ = _wrong(random.Random(8), 6000, derived=False)
    assert wrong > 100


class _NoSkew(asm_v1.Assembler):
    def derive_guard(self, n, start, end):
        sk = self.bus["skew"]
        self.bus["skew"] = 0
        try:
            return super().derive_guard(n, start, end)
        finally:
            self.bus["skew"] = sk


class _NoPpm(asm_v1.Assembler):
    def derive_guard(self, n, start, end):
        ppm = self.bus["ppm"]
        self.bus["ppm"] = 0
        try:
            return super().derive_guard(n, start, end)
        finally:
            self.bus["ppm"] = ppm


def test_negative_controls_each_guard_term_is_needed():
    """Second review, 18 Nov: dropping the skew term, or the ppm terms, from the derived guard each
    gives wrong verdicts on the same brute force; so does declaring the old 30%-70% threshold range
    when the pads really switch at 24%-61% (JEDEC LVCMOS33)."""
    for cls in (_NoSkew, _NoPpm):
        wrong, _ = _wrong(random.Random(9), 6000, asm_cls=cls)
        assert wrong > 10, cls.__name__

    class _Old(asm_v1.Assembler):  # declares 30-70 whatever the source says
        def directive_bus(self, rest):
            super().directive_bus(rest)
            self.bus["vil"], self.bus["vih"] = Fraction(3, 10), Fraction(7, 10)
    wrong, _ = _wrong(random.Random(10), 12000, asm_cls=_Old, physics_vil_vih=(0.242, 0.606))
    assert wrong > 0   # (10 of 12,000 with this seed; the counterexample below is one of the kind)


def test_reviewer_counterexample_slow_scl_rise_low_threshold():
    """Second review, 18 Nov: legal tSU;DAT = 100 ns, SCL rising through 2.2 kohm x 100 pF (186 ns,
    30%-70%), pad threshold 24% of the supply. The pads see SCL's rise 17.5 ns before its 30%
    crossing: the pad interval is 82.5 ns = 4.95 cycles, and m can read 3. Declared with the old
    30%-70% assumption that was a VIOLATION; with the pad's real range it must not be."""
    def bound(vil, vih):
        a = asm_v1.Assembler(60e6)
        a.assemble(f""".bus ppm 0, skew 0ns, vil {vil}, vih {vih}
.line SDA, 0, rise rc 2200 100e-12, fall scope 20ns
.line SCL, 1, rise rc 2200 100e-12, fall scope 20ns
.bound 0, min, 100ns, SDA any last, SCL rise first
 nop""")
        n_lo, width, is_max = a.bounds[0]
        return n_lo - ((1 << 20) if n_lo & 0x80000 else 0), width, is_max
    assert verdict_rule(3, *bound(0.3, 0.7), 0) == "VIOL"        # the old assumption: wrong
    assert verdict_rule(3, *bound(0.242, 0.606), 0) != "VIOL"    # the pad's range: no claim
    for m in range(0, 30):  # and no m that the true 100 ns (legal) can give is a VIOLATION
        if abs(m - 4.95) < 2:
            assert verdict_rule(m, *bound(0.242, 0.606), 0) != "VIOL"


def test_bus_declaration_errors():
    for src in (".line A, 0, rise scope 1ns, fall scope 1ns",               # no .bus
                ".bus ppm 10\n",                                              # skew missing
                ".bus ppm 10, skew 1ns\n",                                    # threshold range missing
                ".bus ppm 10, skew 1ns, vil 0.7, vih 0.3\n",                  # vil > vih
                ".bus ppm 10, skew 1ns, vil 0.3, vih 0.7\n.line A, 0, rise scope 1ns",          # fall missing
                ".bus ppm 10, skew 1ns, vil 0.3, vih 0.7\n.line A, 0, rise scope 1ns, fall scope 1ns\n.bound 0, min, 1us, A up first, A fall last"):
        try:
            asm_v1.Assembler(60e6).assemble(src + "\n nop")
        except asm_v1.AsmError:
            continue
        raise AssertionError(f"must be refused: {src!r}")


# ---------------------------------------------------------------- flag W: twin

# The program holds the first snapshot (a CH0 edge), waits until every window has closed, and halts
# at `near` if flag W is set, one word earlier otherwise.
W_PROG = """
.twin 1, 10, any
.twin 0, TW0, rise
        trig CH0, TRIG
        tmon 1023, x16
        waits
        mark
        waitd 40             ; let every window close
        jw   near
        halt
near:   halt
"""


def w_prog(tw0=10, trig="rise"):
    return W_PROG.replace("TW0", str(tw0)).replace("TRIG", trig)


def w_run(levels, src=None):
    """levels: (ch0, ch1) per cycle after the program waits for its first snapshot."""
    md = run_program(src or w_prog())
    for c0, c1 in [(0, 0)] * 10 + levels + [levels[-1]] * 80:
        md.step((c0 << 4) | (c1 << 5), 0)
    assert md.state == "halted"
    return md.pc


def near_pc():
    a = asm_v1.Assembler(60e6)
    a.assemble(w_prog())
    return a.names["near"]


def after(gap):   # CH0 rises (the trigger), CH1 rises `gap` cycles later; CH1 is no trigger at all
    return [(1, 0)] * gap + [(1, 1)]


def before(gap):  # CH1 rises, CH0 rises (the trigger) `gap` cycles later
    return [(0, 1)] * gap + [(1, 1)]


def test_flag_w_after_side_any_edge_of_another_channel():
    """H5 (review of 18 Nov): ANY edge of another channel marks the trigger, not only a trigger hit."""
    near = near_pc()
    assert w_run(after(5)) == near
    assert w_run(after(10)) == near    # TWIN[1] = 10: inside
    assert w_run(after(11)) == near - 1
    assert w_run(after(1)) == near - 1  # 1 cycle: ORD (flag A), not W


def test_flag_w_before_side_with_the_triggers_own_window():
    """H1 (review of 18 Nov): an edge of another channel shortly BEFORE the trigger, within the window
    of the trigger's own channel and direction (TWIN[0][rise] here)."""
    near = near_pc()
    assert w_run(before(5)) == near
    assert w_run(before(10)) == near
    assert w_run(before(11)) == near - 1
    assert w_run(before(5), w_prog(tw0=0)) == near - 1           # no window for CH0's rise
    src = w_prog().replace(".twin 0, 10, rise", ".twin 0, 10, fall")
    assert w_run(before(5), src) == near - 1                     # a window for CH0's FALL only


def test_flag_w_own_channel_never_counts():
    near = near_pc()
    src = w_prog(trig="any")
    assert w_run([(1, 0)] * 5 + [(0, 0)], src) == near - 1       # CH0 rises then falls: its own channel


def test_flag_w_marks_every_open_snapshot_not_only_the_newest():
    """H2 (review of 18 Nov): CH0 rises (snapshot 1, held), falls 4 cycles later (snapshot 2), and CH1
    rises 7 cycles after the first edge: inside the first snapshot's window too."""
    near = near_pc()
    src = w_prog(trig="any")
    assert w_run([(1, 0)] * 4 + [(0, 0)] * 3 + [(0, 1)], src) == near


def test_twin_refuses_bad_operands():
    """`.twin` / `.tshort` are image configuration since review 9; the old instructions are refused."""
    for bad in (".twin 1, 64, any", ".twin 1, 10, last", ".twin 1, 10", ".tshort 1, 63", ".tshort 4, 5",
                "twin 1, 10, any", "tshort 1, 5"):
        try:
            asm_v1.Assembler(60e6).assemble(bad)
        except asm_v1.AsmError:
            continue
        raise AssertionError(f"must be refused: {bad!r}")


# ---------------------------------------------------------------- stats for all 16 bounds; G

STATS_PROG = """
.bound 0, max, 10us
.bound 9, max, 10us
.bound 10, min, 10us
        trig CH0, fall
        tmon 1023, x16
        waits
        tsget X, 0, rise
        tsget Y, 0, fall
        resync
        judge 0              ; PASS
        judge 9              ; PASS
        judge 10             ; VIOLATION
        judge 10, raw, flag  ; (J: no stats)
        desync
        judge 9              ; poisoned
        halt
"""


def stats_run(gword=0, pins=None):
    md = run_program(STATS_PROG, pins=pins, gword=gword)
    ch0 = 1 << 4
    uo = []
    for ui in [ch0] * 30 + [0] * 60:
        md.step(ui, 0)
        uo.append(md.pins())
    assert md.state == "halted"
    return md, uo


def test_stats_count_every_bound_and_keep_min_max_for_bounds_0_to_3():
    """Owner, 17 Nov: count-only counters (pass, viol, indet, poisoned) for all 16 bounds; min / max
    of m only for bounds 0-3. (Before: bounds 4-15 had no stats at all.)"""
    md, _ = stats_run()
    assert md.stats[0][:3] == [1, 0, 0] and md.stats[0][3] == md.stats[0][4] == 30
    assert md.stats[9] == [1, 0, 0, None, None, 1]          # a PASS and a poisoned JUDGE; no min / max
    assert md.stats[10] == [0, 1, 0, None, None, 0]         # the flag JUDGE is not counted
    md.stats_latch(10)
    assert [md.stats_read(i) for i in range(6)] == [0, 1, 0, 0, 0, 0]


G_PIN = 8   # uo_out[0]


def test_g_pulses_the_chosen_pin_for_every_non_pass_verdict():
    pins = {G_PIN: (3, 1)}
    for gword, pulses in ((0x8000 | G_PIN, 2), (0xC000 | G_PIN, 1), (0, 0)):   # all non-PASS / VIOL only / off
        md, outs = stats_run(gword, pins)
        level = [uo & 1 for _, _, uo in outs]
        rises = sum(1 for a, b in zip(level, level[1:]) if b and not a)
        assert rises == pulses, (hex(gword), rises)
        assert sum(level) == pulses                         # one cycle each (length field 0)
    md, outs = stats_run(0x8000 | (3 << 4) | G_PIN, pins)  # length 4
    assert sum(uo & 1 for _, _, uo in outs) == 3 + 4   # two pulses 3 cycles apart: the second restarts the first


def test_g_pin_must_be_configured_for_it():
    """The RUN check refuses a pulse pin that is not configured as owner 3, push-pull (negative control:
    an engine could otherwise drive the same pin)."""
    a = asm_v1.Assembler(60e6)
    img = a.image(a.assemble(STATS_PROG), size=64)
    md = Model(64)
    g = asm_v1.global_image({G_PIN: (1, 1)}, g=0x8000 | G_PIN)
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, asm_v1.crc16(g))
    md.set_crc(1, asm_v1.crc16(img))
    assert md.run()
    for _ in range(300):
        md.step(0, 0)
    assert md.crc_fail and md.state == "halted"


# ---------------------------------------------------------------- M: an old timestamp is an answer

M_PROG = """
.bound 0, min, 10us
.bound 1, max, 10us
.bound 2, min, 0ns
        trig CH0, rise
        tmon 1023, x16
        waits
        jt   1
        tsget X, 1, rise
        tsget Y, 0, rise     ; the trigger edge: young
        resync
        judge 0              ; min 10 us
        judge 1              ; max 10 us
        judge 2, flag        ; J: Y certainly after X?
        nop
        halt
"""


def m_run(ch1, gap, young=None, prog=M_PROG):
    """ch1: the CH1 levels after RUN (a list, per cycle); then `gap` cycles; then CH0 rises."""
    old = Model.M_YOUNG
    if young is not None:
        Model.M_YOUNG = young
    try:
        md = run_program(prog)
        last = 0
        for v in ch1:
            md.step(v << 5, 0)
            last = v
        for _ in range(gap):
            md.step(last << 5, 0)
        for _ in range(60):
            md.step((1 << 4) | (last << 5), 0)
    finally:
        Model.M_YOUNG = old
    assert md.state == "halted"
    hdrs = []
    while (v := md.verdict_pop()) is not None:
        hdrs.append(v)
    return md, [(["INDET", "PASS", "VIOL"][h >> 14], h & 0x3000) for h in hdrs]


def test_m_an_old_edge_seen_since_run_gives_the_one_sided_answer():
    """CH1 rises 20,000 cycles (> a quarter range) before CH0's rise: min 10 us PASS, max 10 us
    VIOLATION, J "certainly after" (C = 1); before M (or below a quarter range with an exact m) the
    same verdicts come from m itself."""
    md, v = m_run([0] * 10 + [1] * 10, 20000)
    assert v == [("PASS", 0), ("VIOL", 0)] and md.C == 1 and md.A == 0
    old, Model.MODEL_M = Model.MODEL_M, False
    try:
        md, v = m_run([0] * 10 + [1] * 10, 20000)
    finally:
        Model.MODEL_M = old
    assert [x[0] for x in v] == ["INDET", "INDET"] and md.A == 1   # before M: stale = a blank


def test_m_an_edge_not_seen_since_run_orders_but_gives_no_interval():
    """CH1 never changed since RUN (its rise register stale, never seen): the reported JUDGEs stay
    CAN'T TELL (the edge may never have happened), the order test (J) says "certainly after"."""
    md, v = m_run([], 20000)
    assert [x[0] for x in v] == ["INDET", "INDET"] and md.C == 1 and md.A == 0


def test_m_negative_control_young_needs_the_margin():
    """X (CH1's rise) just stale, Y (CH1's fall, 6 cycles later) still fresh but nearly stale: the true
    interval is 6 cycles. With "young" = younger than M_SPAN at the capture, Y is not young: CAN'T TELL.
    Without the margin (young = any fresh edge) M claims Y - X >= 8,192 cycles: a wrong PASS."""
    prog = M_PROG.replace("tsget Y, 0, rise     ; the trigger edge: young", "tsget Y, 1, fall")
    q = 1 << 14
    md, v = m_run([0] * 10 + [1] * 6 + [0], q - 7, prog=prog)
    assert v[0][0] == "INDET"
    md, v = m_run([0] * 10 + [1] * 6 + [0], q - 7, young=q, prog=prog)
    assert v[0] == ("PASS", 0)  # wrong: the true interval is 6 cycles, the bound 600


# ---- review 7 S2: the short-level taint's hardware form equals the edge history it replaced ----

class _HistTaint(Model):
    """The 19 Nov model's taint (a per-channel history of the last 16 edges), kept here only as the
    reference: at every JUDGE it is compared with the hardware form (per-register short bits, a
    6-bit level age per channel, and per snapshot / tag a copied short bit + an "open" bit)."""
    diffs = None
    compared = 0
    tainted = 0

    def _hist(self, tag):
        if tag[3] is None:
            return 0
        ch, kind, ts = tag[3]
        hist = self.levels[ch]
        for k in range(len(hist) - 1, -1, -1):
            t, e = hist[k]
            if e == kind and (t & 0xFFFF) == ts:
                before = t - hist[k - 1][0] if k > 0 else None
                after = (hist[k + 1][0] if k + 1 < len(hist) else self.abs_now) - t
                lim = self.short[ch]
                return int((before is not None and before <= lim) or after <= lim)
        return 1

    def _judge(self, f):
        for reg in ("X", "Y"):
            t = self.tag[reg]
            if t[3] is not None and not t[0]:  # a usable (fresh) timestamp
                a, b = self._hist(t), self._tainted(t)
                type(self).compared += 1
                type(self).tainted += a
                if a != b:
                    type(self).diffs.append((reg, t[3], a, b, self.abs_now))
        return super()._judge(f)


def test_taint_hardware_form_equals_the_edge_history_it_replaced():
    """Review 7 S2: RTL cannot keep a 16-edge history. The taint is now computed from a small state
    (ISA-V1-DIFF 2.F, hardware): it must give the same answer as the history at every JUDGE of the
    I2C referee on glitchy traffic (levels down to 2 cycles, both declared buses' thresholds,
    depths 1, 2, 4: queued snapshots whose registers are overwritten while they wait)."""
    sys.path.insert(0, str(HERE))
    import test_ref_i2c as R
    import test_ref_i2c_gate as G
    n = 0
    for src in G.BUSES.values():
        for depth in (1, 2, 4):
            for name, seed, n_, spread, hd, floor in R.MIXES[3:5]:
                _HistTaint.diffs = []
                sda, scl = R.i2c_wave(random.Random(seed + depth), 12, spread=spread, hd_dat_ns=hd, floor=floor)
                R.run_referee(sda, scl, R.PK, depth, src=src, model=_HistTaint)
                assert _HistTaint.diffs == [], _HistTaint.diffs[:5]
                n += 1
    assert n == 12 and _HistTaint.compared > 5000 and _HistTaint.tainted > 200, (_HistTaint.compared, _HistTaint.tainted)


# ---- review 7 F2: the judge-channel mux changes between RUNs ----

MUX_PROG = """
.bound 0, min, 5us, 0ns, 0ns   ; toy rule: CH1 high at least 5 us (longer than the RUN check)
        trig CH1, fall
next:   rel
wait:   waits
        jt   wait
        tsts 1, tfall
        resync
        tsget X, 1, rise
        tsget Y, 1, fall
        judge 0
        jmp  next
"""


def _mux_model(src, mux0, words=128):
    a = asm_v1.Assembler(60e6, words)
    img = a.image(a.assemble(src))
    md = Model(words=words, depth=2)

    def load(mux):
        g = asm_v1.global_image({}, mux=mux)
        for i, x in enumerate(g):
            assert md.write_global(i, x)
        md.set_crc(0, asm_v1.crc16(g))
    load(mux0)
    for i, x in enumerate(img):
        md.write_engine(i, x)
    md.set_crc(1, asm_v1.crc16(img))
    return md, load


def m_mux_run():
    """The review's m_mux.py: RUN with ch1 = uio_in[0] (line A); A pulses low; HALT; ch1 -> ui_in[5]
    (line B, high all along: legal for "high >= 5 us"); RUN; B falls. -> verdict headers."""
    md, load = _mux_model(MUX_PROG, [0, 1, 0, 0])
    lv = {"A": 1, "B": 1}
    out = []

    def step(n=1):
        for _ in range(n):
            md.step((lv["B"] << 5) | (1 << 4), lv["A"])
            v = md.verdict_pop()
            if v is not None:
                out.append(v)
    assert md.run()
    step(300)
    lv["A"] = 0
    step(100)
    lv["A"] = 1
    step(20)
    md.halt()
    step(2)
    load([0, 0, 0, 0])
    assert md.run()
    step(205)
    lv["B"] = 0
    step(60)
    return out


def test_f2_mux_change_between_runs_gives_no_violation_on_legal_traffic():
    """Review 7 F2 (m_mux.py), a regression: after the mux change ch1's rise register still holds line
    A's fresh rise, not SEEN since RUN. A reported JUDGE flags every timestamp not SEEN since RUN, so
    line B's first fall is CAN'T TELL (flagged), never the review's VIOLATION. Negative control: without
    the rule the VIOLATION comes back."""
    hdrs = m_mux_run()
    assert hdrs and all(h >> 14 == 0 for h in hdrs), [hex(h) for h in hdrs]
    assert any(h >> 13 & 1 for h in hdrs)  # flagged FX: X (A's rise) not seen since RUN
    old, Model.SEEN_RULE = Model.SEEN_RULE, False
    try:
        bad = m_mux_run()
    finally:
        Model.SEEN_RULE = old
    assert any(h >> 14 == 2 for h in bad), [hex(h) for h in bad]


J_MUX_PROG = """
.bound 0, min, 1000, 0ns, 0ns  ; J: was CH0's last rise at least 1000 cycles before this CH1 fall?
.bound 1, min, 0ns, 0ns, 0ns   ; reported when J says no / cannot tell
.bound 2, min, 0ns, 0ns, 0ns   ; reported when J says yes
        trig CH1, fall
next:   rel
wait:   waits
        jt   wait
        tsts 1, tfall
        resync
        tsget X, 0, rise
        tsget Y, 1, fall
        judge 0, flag
        tsget X, 1, fall      ; (C valid from the next instruction) X = Y = this fall: both SEEN
        jc   yes
        judge 1
        jmp  next
yes:    judge 2
        jmp  next
"""


def j_mux_run():
    """ch0 = uio_in[0] (line A) rises long before; line B (ui_in[4]) rises 10 cycles before the mux
    write (A selected: never latched); ch0 -> B; RUN; CH1 falls. B's true last rise is about 300
    cycles before that fall, A's (still in the register, fresh) about 1,500: an order test that takes
    the register as exact says "at least 1000 cycles" about line B. -> the bound the program reports."""
    md, load = _mux_model(J_MUX_PROG, [1, 0, 0, 0])
    lv = {"A": 0, "B": 0, "C": 1}
    out = []

    def step(n=1):
        for _ in range(n):
            md.step((lv["C"] << 5) | (lv["B"] << 4), lv["A"])
            v = md.verdict_pop()
            if v is not None:
                out.append(v)
    assert md.run()
    step(300)
    lv["A"] = 1
    step(1200)
    lv["B"] = 1
    step(10)
    md.halt()
    step(2)
    load([0, 0, 0, 0])
    assert md.run()
    step(250)
    lv["C"] = 0
    step(60)
    return [(h >> 4) & 15 for h in out]


def test_f2_order_test_after_a_mux_change_never_answers_from_another_source():
    """Review 7 F2, the flag JUDGE's side: an order test may use an edge not SEEN since RUN only as
    "at least PRE_SPAN (64) cycles before" a SEEN one (the current source's last edge of that kind came
    before the mux write, so more than the RUN check before any SEEN edge, whatever the register holds):
    J says CAN'T TELL against a 1000-cycle bound, and the program reports bound 1. Negative control:
    taking the register as exact (the rule off) answers about line A (bound 2)."""
    assert j_mux_run() == [1]
    old, Model.SEEN_RULE = Model.SEEN_RULE, False
    try:
        assert j_mux_run() == [2]
    finally:
        Model.SEEN_RULE = old


def test_f2_pre_run_order_test_still_answers_small_bounds():
    """The documented pre-RUN use stays: with no mux change, an order test against a small bound takes
    a pre-RUN edge as before every SEEN one (the I2C referee's J14 at the first START after RUN)."""
    src = J_MUX_PROG.replace(".bound 0, min, 1000, 0ns, 0ns", ".bound 0, min, 40, 0ns, 0ns")
    md, load = _mux_model(src, [0, 0, 0, 0])
    out = []
    for k in range(2000):
        ch0 = int(k >= 600)          # CH0 rises after the RUN check (~169 cycles): SEEN
        ch1 = int(k < 1500)
        if k == 0:
            assert md.run()
        md.step((ch1 << 5) | (ch0 << 4), 0)
        v = md.verdict_pop()
        if v is not None:
            out.append((v >> 4) & 15)
    assert out == [2]  # CH0's rise (SEEN, 900 cycles before) - exact: at least 40
    md, load = _mux_model(src, [0, 0, 0, 0])
    out = []
    for k in range(2000):
        ch0 = int(k >= 50)           # CH0 rises during the RUN check: fresh, NOT seen
        ch1 = int(k < 1500)
        if k == 0:
            assert md.run()
        md.step((ch1 << 5) | (ch0 << 4), 0)
        v = md.verdict_pop()
        if v is not None:
            out.append((v >> 4) & 15)
    assert out == [2]  # not SEEN, |m| >= 64: one-sided "at least 64": PASS against 40


def test_s5_referee_has_no_bitstream_unit():
    """Review 7 S5: the Referee engine has no CRC / stuffing unit. As every opcode an engine does not
    implement (v0.3: src/engine.v `default: ;`), CRCP and BSC are NOPs, `sho p, crc|stuff` sends SRO's
    bit as data, and flags Z / U read 0 (the Player keeps them)."""
    src = """
        crcp 0x80, hi        ; POLY = 0x8000 (parity)
        bsc  sho, ones       ; L <- 0x8000, tap sho
        jz   z1
        ldsr 1
        jmp  z2
z1:     ldsr 2
z2:     push o
        halt
"""
    for bitstream in (True, False):
        a = asm_v1.Assembler(60e6)
        img = a.image(a.assemble(src), size=64)
        md = Model(64, 2, bitstream=bitstream)
        g = asm_v1.global_image({})
        for i, w in enumerate(g):
            md.write_global(i, w)
        for i, w in enumerate(img):
            md.write_engine(i, w)
        md.set_crc(0, asm_v1.crc16(g))
        md.set_crc(1, asm_v1.crc16(img))
        assert md.run()
        for _ in range(300):
            md.step(0, 0)
        # Player: L = 0x8000 != 0 -> Z = 0 -> push 1. Referee: CRCP / BSC are NOPs (L, POLY stay 0), and
        # Z reads 0 although L == 0 -> push 1 as well
        assert md.out_pop() == 1
        assert (md.L, md.POLY) == ((0x8000, 0x8000) if bitstream else (0, 0))


def test_s1_short_level_formula_is_the_additive_one():
    """Review 7 S1: one TSHORT formula everywhere (asm_v1.short_level, isa_v1.yaml TSHORT, ISA-V1-DIFF
    2.F): SHORT = ceil((max(R_hi + F_hi, F_lo + R_lo) + tsp + skew)(1 + ppm) + 2), at least 5. Recomputed
    here independently (closed forms of the RC / linear edges) for the example buses: fast 7, slow 20,
    slow with a 250 ns SCL fall 37; the yaml states the same formula."""
    f = 60e6

    def span(T_ns, shapes, v0, v1, rise):
        tau = T_ns / math.log(7 / 3)
        out = []
        for k in shapes:
            if k == "lin":
                out.append(abs(v1 - v0) * T_ns / 0.4)
            else:
                out.append(abs(tau * (math.log(1 - v0) - math.log(1 - v1)) if rise else tau * (math.log(v0) - math.log(v1))))
        return max(out)

    def short(rise, rshape, fall, fshape, skew, tsp=50.0, vil=0.242, vih=0.606, ppm=100e-6):
        top, bot = max(0.7, vih), min(0.3, vil)
        hi = span(rise, rshape, vil, top, True) + span(fall, fshape, top, vil, False)
        lo = span(fall, fshape, vih, bot, False) + span(rise, rshape, bot, vih, True)
        return max(5, math.ceil(((max(hi, lo) + tsp + skew) * 1e-9 * f) * (1 + ppm) + 2))

    rc = 0.8473 * 2200 * 100e-12 * 1e9
    want = {"fast": (short(10, ("lin", "exp"), 10, ("lin", "exp"), 2), short(10, ("lin", "exp"), 10, ("lin", "exp"), 2)),
            "slow": (short(rc, ("exp",), 20, ("lin", "exp"), 5), short(rc, ("exp",), 20, ("lin", "exp"), 5)),
            "slowfall": (short(rc, ("exp",), 20, ("lin", "exp"), 5), short(rc, ("exp",), 250, ("lin", "exp"), 5))}
    assert want == {"fast": (7, 7), "slow": (20, 20), "slowfall": (20, 37)}
    sys.path.insert(0, str(HERE))
    import analog_i2c as I
    for bus, (sda, scl) in want.items():
        a = asm_v1.Assembler(60e6)
        a.assemble(I.BUSES[bus]["src"])
        assert (int(a.names["SDA_SHORT"]), int(a.names["SCL_SHORT"])) == (sda, scl), bus
    yaml_text = (HERE.parent / "isa_v1.yaml").read_text()
    assert "ceil((max(R_hi + F_hi, F_lo + R_lo) + tsp + skew) x (1 + ppm) + 2), at least 5" in yaml_text
    assert "at least ceil(tsp" not in yaml_text


def test_n3_tsp_tie_break_is_earliest_first():
    """Review 7 N3: "spikes removed shortest first" is not total: on H, L 30 ns, H 30 ns, L the two
    spikes are equally short and the surviving fall moves 60 ns with the order. Our definition removes
    the EARLIEST of equally short spikes first (ISA-V1-DIFF 2.F): the low spike goes, the fall at 60 ns
    stays; and a strictly shorter later spike still goes first."""
    sys.path.insert(0, str(HERE))
    import analog_i2c as I
    e = lambda d, t: (d, t, t, 0, 0)  # noqa: E731  (dir, first, last, segs)
    es = [e(0, 0.0), e(1, 30.0), e(0, 60.0)]
    assert I.spike_filter(es) == [e(0, 60.0)]
    es = [e(0, 0.0), e(1, 30.0), e(0, 59.0)]  # the high spike (29 ns) is shorter: it goes first
    assert I.spike_filter(es) == [e(0, 0.0)]


# ---- v1 (T), Part B: tnow ----

NOW_PROG = """
.bound 0, max, 100, 0ns, 0ns   ; the level after CH0's fall: at most 100 cycles
.bound 1, min, 100, 0ns, 0ns   ; ... at least 100 cycles
        trig CH0, fall
        tmon 1023, x16
        waits
        tsts 0, tfall
        resync
        rel
        mark
        waitd WAIT
        tsget X, 0, fall
        tnow Y
        judge 0
        judge 1
        tnow X
        judge 0              ; X = NOW: never answered
        halt
"""


def now_run(wait, rise_after=None, live=True):
    """CH0 falls at cycle 10 (after the RUN check); optionally rises `rise_after` cycles later; the
    program judges fall -> NOW about `wait` cycles after handling the fall. -> [(bound, verdict, m, fx)]."""
    old, Model.NOW_LIVE = Model.NOW_LIVE, live
    try:
        md = run_program(NOW_PROG.replace("WAIT", str(wait)), cycles_before=200, words=64)
        out = []
        for k in range(wait + 400):
            lv = 0 if k >= 10 and (rise_after is None or k < 10 + rise_after) else 1
            md.step(lv << 4, 0)
            v = md.verdict_pop()
            if v is not None:
                out.append(((v >> 4) & 15, ["INDET", "PASS", "VIOL"][v >> 14], v >> 13 & 1))
        return out
    finally:
        Model.NOW_LIVE = old


def test_tnow_judges_the_long_side_only_while_the_level_lasts():
    """`tnow`: an edge -> NOW interval is answered one-sided (max VIOLATION / min PASS, never max PASS
    or min VIOLATION) and only while the edge is still its channel's latest; X = NOW is never answered."""
    # level still going on, about 200 cycles after the fall: max 100 VIOLATION, min 100 PASS
    assert now_run(200)[:2] == [(0, "VIOL", 0), (1, "PASS", 0)]
    # about 30 cycles: m - 2 < 100: CAN'T TELL on both (never a max PASS / min VIOLATION), not flagged
    assert now_run(30)[:2] == [(0, "INDET", 0), (1, "INDET", 0)]
    # the level ended (CH0 rose 60 cycles after its fall) before the JUDGE: flagged CAN'T TELL
    assert now_run(200, rise_after=60)[:2] == [(0, "INDET", 1), (1, "INDET", 1)]
    # X = NOW: flagged CAN'T TELL
    assert now_run(200)[2] == (0, "INDET", 1)


def test_tnow_negative_control_without_the_liveness_check():
    """Without the check that X is still its channel's latest edge, an ended 60-cycle level is
    judged as if it were still going on: max 100 VIOLATION, min 100 PASS: both wrong."""
    assert now_run(200, rise_after=60, live=False)[:2] == [(0, "VIOL", 0), (1, "PASS", 0)]


def test_tnow_assembles_as_tsget_any_and_refuses_bad_operands():
    a = asm_v1.Assembler(60e6)
    (w,) = a.assemble("tnow Y")
    assert asm_v1.decode_word(w) == ("tsget", {"r": 1, "ch": 0, "e": 3})
    for bad in ("tnow", "tnow Z", "tnow X, Y", "tsget X, 0, any"):
        try:
            asm_v1.Assembler(60e6).assemble(bad)
        except asm_v1.AsmError:
            continue
        raise AssertionError(f"{bad!r} assembled")

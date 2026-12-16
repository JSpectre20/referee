# SPDX-License-Identifier: Apache-2.0
"""Tests for the ISA toolchain: generator, assembler, model (no simulator needed).

    cd test && pytest tools -v
"""

import random
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import isa_tables as T  # noqa: E402
import refasm  # noqa: E402
import refmodel  # noqa: E402
from refmodel import Model, verdict_rule  # noqa: E402

sys.path.insert(0, str(ROOT / "spike"))
import asm_v1  # noqa: E402
import model_v1  # noqa: E402

FW = ROOT / "firmware" / "engine"


def test_generated_files_are_up_to_date():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "isagen.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_opcodes_unique_and_reserved_unused():
    ops = [v["opcode"] for v in T.INSTR.values()]
    assert len(ops) == len(set(ops))
    assert not set(ops) & set(T.RESERVED_OPCODES)
    assert T.RESERVED_OPCODES == [0x1A, 0x1B]  # ISA v1: TWIN / TSHORT became image configuration


def test_encode_decode_round_trip():
    rng = random.Random(1)
    for m, spec in T.INSTR.items():
        for _ in range(50):
            vals = {}
            for f, _opt in spec["operands"]:
                hi, lo = T.FIELDS[f]
                vals[f] = rng.randrange(1 << (hi - lo + 1))
            w = refasm.encode_word(m, vals)
            m2, vals2 = refasm.decode_word(w)
            assert (m2, vals2) == (m, vals), (m, vals, hex(w))


def asm(src, clock=60e6):
    a = refasm.Assembler(clock)
    return a, a.assemble(src)


def test_time_literals_round_to_nearest_cycle():
    a, w = asm("waitd 8.68us")
    assert refasm.decode_word(w[0]) == ("waitd", {"n": 521})  # 520.8 -> 521
    assert any("520.800" in n for n in a.notes)


def test_long_waitd_is_split_exactly():
    a, w = asm("waitd 6250")
    assert [refasm.decode_word(x)[1]["n"] for x in w] == [2047, 2047, 2047, 109]
    assert any("+3 words" in n for n in a.notes)


def test_timeouts_round_up_and_use_x16():
    _, w = asm("tmon 250us")  # 15000 cycles -> 938 x 16 = 15008
    assert refasm.decode_word(w[0]) == ("tmon", {"t": 938, "x16": 1})
    _, w = asm("tmo 1000")
    assert refasm.decode_word(w[0]) == ("tmo", {"t": 1000, "x16": 0})
    _, w = asm("tmon 1023, x16")
    assert refasm.decode_word(w[0]) == ("tmon", {"t": 1023, "x16": 1})
    with pytest.raises(refasm.AsmError):
        asm("tmon 2ms")  # 120000 cycles > 16368


def test_aliases_and_enums():
    _, w = asm("x: jnc x\njt x\ntsget Y, 3, last\njudge 5, raw, nonpass\ntrig CH2, fall\ntrig CH0|CH3, any\njnw x")
    assert refasm.decode_word(w[0]) == ("br", {"c": T.ENUMS["c"]["nC"], "pa": 0})
    assert refasm.decode_word(w[1]) == ("br", {"c": T.ENUMS["c"]["T"], "pa": 0})
    assert refasm.decode_word(w[2]) == ("tsget", {"r": 1, "ch": 3, "e": 2})
    assert refasm.decode_word(w[3]) == ("judge", {"b": 5, "raw": 1, "push": 1})
    assert refasm.decode_word(w[4]) == ("trig", {"tm": 4, "e": 1})
    assert refasm.decode_word(w[5]) == ("trig", {"tm": 9, "e": 3})
    assert refasm.decode_word(w[6]) == ("br", {"c": T.ENUMS["c"]["nW"], "pa": 0})
    # ISA v1 T (RTL v1 slice 9): `tnow X|Y` is TSGET with e = any, ch 0 (refused before slice 9)
    _, w = asm("tnow X\ntnow Y\ntsget Y, 0, any")
    assert [refasm.decode_word(x) for x in w] == [("tsget", {"r": 0, "ch": 0, "e": 3}), ("tsget", {"r": 1, "ch": 0, "e": 3}),
                                                 ("tsget", {"r": 1, "ch": 0, "e": 3})]
    for bad in ("trig CH0, last", "trig 1, rise", "shi 3, crc", "tnow", "tnow Z", "tnow X, Y"):
        with pytest.raises(refasm.AsmError):
            asm(bad)


def test_encodings_are_the_tags():
    """isa.yaml's encodings (RTL v1 slice 2) are the tag's (spike/isa_v1.yaml, isa-v1.0)."""
    sys.path.insert(0, str(ROOT / "spike"))
    import isa_tables_v1 as V
    assert (T.FIELDS, T.ENUMS, T.ALIASES, T.FLAG_KEYWORDS, T.RESERVED_OPCODES) == \
        (V.FIELDS, V.ENUMS, V.ALIASES, V.FLAG_KEYWORDS, V.RESERVED_OPCODES)
    assert {k: (v["opcode"], v["operands"]) for k, v in T.INSTR.items()} == \
        {k: (v["opcode"], v["operands"]) for k, v in V.INSTR.items()}


def test_bounds_two_sided_rounding():
    a, _ = asm(".bound 0, min, 100ns\n.bound 1, max, 600ns", clock=60e6)
    assert a.bounds[0] == (96, 0, 0)  # 6 cycles exactly = 96/16
    assert a.bounds[1] == (576, 0, 1)
    a, _ = asm(".bound 2, min, 600ns", clock=48e6)  # 28.8 cycles = 460.8/16
    assert a.bounds[2] == (460, 1, 0)  # (n_lo, width, is_max): v0.3's inexact is width 1


def test_bounds_guard_band_isa_v1_d():
    """ISA v1 D (RTL v1 slice 4): n_lo = floor(N - g_minus) (signed), width = ceil(N + g_plus) - n_lo;
    one guard given = both sides; a width over 1023 is refused, never clipped; the image word is
    {n_lo[3:0], 0, is_max, width[9:0]} (as spike/asm_v1.py)."""
    a, _ = asm(".bound 3, min, 0ns, 50ns\n.bound 4, max, 100ns, 10ns, 0ns", clock=60e6)
    assert a.bounds[3] == ((-48) & 0xFFFFF, 96, 0)  # 50 ns = 3 cycles = 48/16 on each side
    assert a.bounds[4] == (86, 10, 1)  # 96 - 9.6 -> 86; ceil(96) - 86 = 10
    v = asm_v1.Assembler(60e6)
    v.assemble(".bound 3, min, 0ns, 50ns\n.bound 4, max, 100ns, 10ns, 0ns")
    assert v.bounds[3:5] == a.bounds[3:5]
    img = a.image([])
    pw = refasm.program_words(0)
    assert img[pw + 6:pw + 10] == [0xFFFD, (0 << 12) | 96, 5, (6 << 12) | (1 << 10) | 10]
    with pytest.raises(refasm.AsmError, match="Refused"):
        asm(".bound 0, min, 1us, 1us", clock=60e6)  # width 120 cycles > 1023/16


def test_crc16_ccitt_false_vector():
    assert refasm.crc16_bytes(b"123456789") == 0x29B1
    assert refasm.crc16([0x3132, 0x3334]) == refasm.crc16_bytes(b"1234")


def test_claimed_pins_mask():
    a, w = asm("set 0, 1\nsho 9\nset 3, 0")
    img = a.image(w)
    assert img[refasm.claims_addr(0)] == (1 << 0) | (1 << 9) | (1 << 3)
    assert img[-6:] == [0] * 6, "the configuration words (ISA v1 W / F) are 0 until v1 uses them"


def test_firmware_examples_assemble():
    for f in FW.glob("*.s"):
        for clock in (40e6, 60e6):  # the firmware is clock-independent: both clocks must work
            a = refasm.Assembler(clock)
            words = a.assemble(f.read_text())
            assert 0 < len(words) <= refasm.program_words(0), (f.name, clock)


def test_verdict_rule_is_sound_by_brute_force():
    """For |m - T| < 2 cycles and any true bound in [n_lo, n_lo + width] (ISA v1 D: n_lo signed,
    width 0..1023, in 1/16 cycle): PASS / VIOL never lie, and all three verdicts occur."""
    rng = random.Random(7)
    seen = set()
    for _ in range(20000):
        n_lo = rng.randrange(-400, 400)
        width = rng.choice([0, 1, rng.randrange(1024)])
        n_true = n_lo + Fraction(rng.randrange(0, 64 * width + 1), 64)  # in 1/16 cycle
        t = Fraction(rng.randrange(-64 * 30, 64 * 70), 64)  # true interval, cycles
        m = int(t) + rng.choice([-1, 0, 1, 2])  # any m with |m - T| < 2
        if abs(m - t) >= 2:
            continue
        is_max = rng.randrange(2)
        v = verdict_rule(m, n_lo, width, is_max, invalid=False)
        seen.add(v)
        meets = (t * 16 >= n_true) if not is_max else (t * 16 <= n_true)
        if v == "PASS":
            assert meets, (m, t, n_lo, width, is_max)
        if v == "VIOL":
            assert not meets, (m, t, n_lo, width, is_max)
    assert seen == {"PASS", "VIOL", "INDET"}


def test_wrapper_flag_judge_at_the_built_slices():
    """ISA v1 J through the wrapper with the switches of the slices built (BUILT >= 4): `judge b,
    flag` writes C <- PASS, A <- CAN'T TELL at the end of the cycle after issue (the branch right
    after it reads the old C; a CMP in that cycle loses), ignores the poison (no RESYNC here: the
    RUN poisoned the referee), pushes nothing and counts nothing. Bound 1 is guarded (D)."""
    src = """
.bound 0, min, 10us
.bound 1, min, 0ns, 20ns
        trig CH0, fall
        tmon 1023, x16
        waits
        tsget X, 0, rise
        tsget Y, 0, fall
        ldsr 0x5A
        cmp  0x5A, o         ; C = 1 before the JUDGE
        judge B, flag
        jc   one             ; the instruction right after (its cycle 2): still the OLD C (1)
        halt
one:    judge B, flag        ; again
        cmp  0x00, o         ; its cycle 2: the JUDGE's write wins over this CMP's C = 0
        ja   indet
        jc   pass_
        halt
pass_:  halt
indet:  halt
"""
    assert refmodel.switches()["J"] and refmodel.switches()["D"]
    for bound, high in [(0, 30), (1, 30), (1, 1)]:
        a = refasm.Assembler(60e6)
        a.assemble(src.replace("judge B", f"judge {bound}"))
        lab = a.names
        md = load_and_run(src.replace("judge B", f"judge {bound}"), {})
        assert md.ref.img[lab["one"] + 1] >> 11 == T.INSTR["cmp"]["opcode"]
        ch0 = 1 << 4
        for ui in [0] * (8 + refasm.image_words(0) + 5) + [ch0] * high + [0] * 60:  # the RUN check, then the pulse
            md.step(ui, 0)
        r = md.ref
        assert r.state == "halted" and r.poison and r.fifo_v == [] and r.stats[bound][:3] == [0, 0, 0]
        if (bound, high) == (0, 30):
            assert (r.pc, r.C, r.A) == (lab["one"] + 4, 0, 0)  # 30 cycles < 10 us: VIOLATION
        elif high == 30:
            assert (r.pc, r.C, r.A) == (lab["pass_"], 1, 0)
        else:
            assert (r.pc, r.A) == (lab["indet"], 1)  # 1 cycle against 0 ns guarded: CAN'T TELL


# -----------------------------------------------------------------------------
# Model
# -----------------------------------------------------------------------------


def load_and_run(src, pins, clock=60e6, extra_glob=None):
    a = refasm.Assembler(clock)
    words = a.assemble(src)
    img = a.image(words)
    md = Model()
    g = refasm.global_image(pins)
    for i, w in enumerate(g):
        md.write_global(i, w)
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, refasm.crc16(g))
    md.set_crc(1, refasm.crc16(img))
    assert md.run()
    return md


def test_model_refuses_bad_crc_and_unowned_pins():
    md = Model()
    md.set_crc(0, 1)
    md.run()
    for _ in range(8 + refasm.image_words(0) + 5):  # the whole RUN check
        md.step(0, 0)
    assert md.ref.state == "halted" and md.ref.crc_fail
    a = refasm.Assembler(60e6)
    img = a.image(a.assemble("set 3, 1"))  # claims pin 3, not owned
    md = Model()
    g = refasm.global_image({})
    for i, w in enumerate(img):
        md.write_engine(i, w)
    md.set_crc(0, refasm.crc16(g))
    md.set_crc(1, refasm.crc16(img))
    md.run()
    for _ in range(8 + refasm.image_words(0) + 5):  # the whole RUN check
        md.step(0, 0)
    assert md.ref.state == "halted" and md.ref.crc_fail


def test_model_uart_tx_edges_at_t0_plus_2_plus_k_bit():
    src = (FW / "uart_tx.s").read_text()
    md = load_and_run(src, {0: (1, 1)})  # pin 0: engine 0, push-pull
    md.in_push(0xA5)
    cts_low = 0x00  # ui_in[0] = 0: CTS asserted
    trace, mark_cycle = [], None
    for c in range(200 + 10 * 521 + 50):
        before = md.observe()
        md.step(cts_low, 0)
        trace.append(md.pins()[0] & 1)
        if mark_cycle is None and before["state"] == "running" and md.ref.DL == md.now - 1 and before["pc"] == 5:
            mark_cycle = md.now - 1  # cycle in which MARK issued (pc 5 in uart_tx.s)
    assert mark_cycle is not None
    # trace[c] is the pad level in cycle c+1. Expected: start bit from t0+2, bit k from t0+2+k*BIT.
    bits = [0] + [(0xA5 >> i) & 1 for i in range(8)] + [1]
    for k, lvl in enumerate(bits):
        c0 = mark_cycle + 2 + k * 521
        assert trace[c0 - 1] == lvl, f"bit {k} at cycle {c0}"
        assert trace[c0 - 2] != lvl or k == 0 or bits[k - 1] == lvl, f"edge of bit {k} not exactly at {c0}"


@pytest.mark.parametrize("half,cycles", [("500ns", 30), ("7", 7), ("4", 4)])
@pytest.mark.parametrize("cpol", [0, 1])
@pytest.mark.parametrize("cpha", [0, 1])
def test_model_spi_sck_half_periods_exact(cpha, cpol, half, cycles):
    """spi_cpha0.s / spi_cpha1.s: within a byte, all 15 intervals between its 16 SCK edges are
    exactly HALF cycles, in all four modes. (spi_cpha1.s used to end its bit loop with
    `waitd HALF; loop bit`, which made the active half HALF - 1 and the idle half HALF + 1.)
    Between bytes SCK rests at CPOL, for at least HALF."""
    import referee_host as host

    src = host.set_equ((FW / f"spi_cpha{cpha}.s").read_text(), {"CPOL": cpol, "HALF": half})
    md = load_and_run(src, {4: (1, 1), 5: (1, 1), 6: (1, 1)})  # SCK, MOSI, CS: push-pull
    data = [0xA5, 0x3C, 0x00]
    feed = [x for b in data for x in (host.SPI_DATA, b)] + [host.SPI_END]  # a host that keeps IN full
    edges, prev, cs_seen_low = [], None, False  # (cycle, SCK level after the edge) while CS low
    for c in range(8 + refasm.image_words(0) + 250 + len(data) * 20 * cycles):  # the RUN check, then the frame
        if feed and md.in_push(feed[0]):
            feed.pop(0)
        md.out_pop()
        md.step(0, 0)
        uio = md.pins()[0]
        sck, cs = uio >> 4 & 1, uio >> 6 & 1
        if cs == 0 and md.ref.ran:
            cs_seen_low = True
            if prev is not None and sck != prev:
                edges.append((c, sck))
        prev = sck
    assert cs_seen_low and cs == 1 and sck == cpol, "frame did not end with CS high, SCK idle"
    assert len(edges) == 16 * len(data), f"{len(edges)} SCK edges for {len(data)} bytes"
    for k in range(len(data)):
        byte = edges[16 * k:16 * (k + 1)]
        assert byte[0][1] != cpol, f"byte {k}: first edge is not a leading edge"
        phases = [b[0] - a[0] for a, b in zip(byte, byte[1:])]
        assert phases == [cycles] * 15, (
            f"mode {2 * cpol + cpha} HALF {cycles}: byte {k} SCK phases {phases} "
            f"({'high' if cpol == 0 else 'low'} first)")
        if k:
            gap = byte[0][0] - edges[16 * k - 1][0]
            assert gap >= cycles, f"byte {k}: gap {gap} < HALF"


# -----------------------------------------------------------------------------
# Two engines: the Player (engine 1)
# -----------------------------------------------------------------------------


def test_player_image_layout_and_limits():
    """Image format 5 for both engines (docs/isa-timing.md 0b, diff 24): P program words, 16 x 2
    bound words (the Player's 0), the claimed-pin mask at P + 32, 6 configuration words (0);
    P + 39 words. A target must be below the engine's size (ISA-V1-DIFF 7, post-tag diff 3)."""
    pw = refasm.program_words(refasm.PLAYER)
    a = refasm.Assembler(60e6, refasm.PLAYER)
    src = "set 2, 1\n" + "nop\n" * 62 + "x: set 5, 0\n" + "nop\n" * (pw - 65) + "jmp 0\n"
    words = a.assemble(src)
    assert len(words) == pw
    img = a.image(words)
    assert len(img) == refasm.image_words(refasm.PLAYER) == pw + 39 and img[:pw] == words
    assert img[pw:pw + 32] == [0] * 32 and img[pw + 32] == (1 << 2) | (1 << 5) and img[pw + 33:] == [0] * 6
    assert refasm.claims_addr(refasm.PLAYER) == pw + 32
    short = a.image(a.assemble("nop"))
    assert short[1:pw] == [refasm.HALT_WORD] * (pw - 1), "unused Player words are HALT"
    rw = refasm.program_words(refasm.REFEREE)
    r = refasm.Assembler(60e6, refasm.REFEREE)
    rimg = r.image(r.assemble(".bound 15, max, 1us\nset 1, 0"))  # 1 us = 60 cycles = 960/16
    assert len(rimg) == rw + 39 and rimg[rw + 32] == 1 << 1
    assert rimg[rw + 30] == 960 >> 4 and rimg[rw + 31] == 1 << 10, "bound 15 = the last two bound words"
    assert refasm.Assembler(None, refasm.PLAYER).assemble("nop\n" * 64 + "x: nop\njmp x")[-1] & 0x7F == 64
    with pytest.raises(refasm.AsmError, match="out of range"):
        refasm.Assembler(None, refasm.PLAYER).assemble(f"jmp {pw}")
    with pytest.raises(refasm.AsmError, match="no bounds table"):
        refasm.Assembler(60e6, refasm.PLAYER).assemble(".bound 0, min, 100ns\nnop")
    with pytest.raises(refasm.AsmError, match=f"holds {pw}"):
        refasm.Assembler(None, refasm.PLAYER).assemble("nop\n" * (pw + 1))
    with pytest.raises(refasm.AsmError, match=f"holds {rw}"):
        refasm.Assembler(None, refasm.REFEREE).assemble("nop\n" * (rw + 1))
    b = refasm.Assembler(None, refasm.PLAYER)
    b.assemble("trig CH0, rise\nwaits\njudge 0")
    assert sum("on the Player" in n for n in b.notes) == 3, "referee instructions are reported"


def test_model_player_semantics():
    """The model's Player: WAITS times out (T = 1) at the same cycle (counted from the
    start of execution) a Referee WAITS with no snapshot would, TSGET writes 0, TRIG / REL /
    JUDGE do nothing, S stays 0, the pc runs 63 -> 64 -> ... -> P-1 -> 0 on both engines,
    and the Player's RUN does not clear edge_ts `missed`. The RUN check takes 8 + P + 39
    cycles (format 5)."""
    head = "ldsr 0xAB\nldrc 5\ntsget X, 0, rise\ntrig CH1, rise\nrel\njudge 0, raw\ntmon 20\nwaits\n"
    traces = []
    for e in (refasm.REFEREE, refasm.PLAYER):
        a = refasm.Assembler(60e6, e)
        img = a.image(a.assemble(head + "nop\n" * (a.words_max - 8)))  # straight line to the last word
        md = Model()
        g = refasm.global_image({})
        for i, w in enumerate(g):
            md.write_global(i, w)
        for i, w in enumerate(img):
            md.write_engine(i, w, e)
        md.set_crc(0, refasm.crc16(g))
        md.set_crc(1 + e, refasm.crc16(img))
        md.run(e)
        en, t, checking = md.eng[e], [], 0
        for _ in range(8 + refasm.image_words(e) + 2 * a.words_max + 80):  # the check, then two passes through the program
            md.step(0, 0)
            checking += en.state == "check"
            if en.state == "running":
                t.append((en.pc, en.T, en.S, en.X))
        # the check reads 8 + P + 39 words; the engine runs from the end of the last one
        assert checking == 8 + refasm.image_words(e) - 1 and len(t) > 2 * a.words_max, (checking, len(t))
        traces.append((md, en, t))
    (mr, r, tr), (mp, p, tp) = traces
    n63 = [x[0] for x in tp].index(63)
    assert [x[:2] for x in tr[:n63 + 1]] == [x[:2] for x in tp[:n63 + 1]], "same timing until the pc passes 63"
    assert p.T == 1 and p.S == 0 and p.X == 0 and not p.fifo_v and mp.ref.stats[0][:3] == [0, 0, 0]
    pcs = [x[0] for x in tp]
    for pcs, en in (([x[0] for x in tp], p), ([x[0] for x in tr], r)):
        last = en.words - 1
        assert 64 in pcs and last in pcs and pcs[pcs.index(last) + 1] == 0, "63 -> 64 .. P-1 -> 0"


# -----------------------------------------------------------------------------
# The lockstep model: a wrapper of spike/model_v1.py (tools/refmodel.py)
# -----------------------------------------------------------------------------


def _random_v1_image(rng, words, bitstream):
    a = asm_v1.Assembler(None, words)
    for b in range(16):
        n_lo = rng.randrange(-200, 600)
        a.bounds[b] = (n_lo & 0xFFFFF, rng.randrange(0, 64), rng.randrange(2))
    a.twin = [[rng.randrange(0, 8), rng.randrange(0, 8)] for _ in range(4)]
    a.short = [rng.randrange(0, 8) for _ in range(4)]
    prog = []
    for _ in range(words):
        m = rng.choice([n for n in T.INSTR if n != "halt"])
        vals = {f: rng.randrange(1 << (T.FIELDS[f][0] - T.FIELDS[f][1] + 1)) for f, _ in T.INSTR[m]["operands"]}
        if m == "waitd":
            vals["n"] = rng.randrange(0, 12)
        if m in ("tmo", "tmon"):
            vals["t"], vals["x16"] = rng.randrange(0, 40), 0
        if m in ("jmp", "loop"):  # (post-tag diff 4: a 9-bit field; a target past the size is diff 3's fault)
            vals["a"] = rng.randrange(words)
        prog.append(refasm.encode_word(m, vals))
    img = a.image(prog)
    img[words + 32] &= 0xFF  # claim only pins 0..7 (the tests give them to engine 0)
    return img


@pytest.mark.parametrize("bitstream", [False, True])
def test_wrapper_with_every_switch_on_is_the_tags_model(bitstream):
    """With every slice's switch on, a wrapped engine is spike/model_v1.Model cycle for cycle
    (128 words: no jump target at or above the size, so post-tag diff 3 never applies)."""
    rng = random.Random(11 + bitstream)
    for _ in range(4):
        img = _random_v1_image(rng, 128, bitstream)
        glob = refasm.global_image({p: (1, rng.choice([1, 2])) for p in range(8)}, [0, 0, 0, 0])
        ours = refmodel.V1Engine(0, 128, True, refmodel.switches(99))
        ours.bitstream = bitstream
        tag = model_v1.Model(words=128, depth=2, bitstream=bitstream)
        for md in (ours, tag):
            for i, w in enumerate(glob):
                md.write_global(i, w)
            for i, w in enumerate(img):
                md.write_engine(i, w)
            md.set_crc(0, refasm.crc16(glob))
            md.set_crc(1, refasm.crc16(img))
            md.step(0, 0)
            assert md.run()
        ui = uio = 0
        for c in range(3000):
            if rng.random() < 0.3:
                ui, uio = rng.randrange(256), rng.randrange(256)
            for md in (ours, tag):
                if c % 7 == 0:
                    md.in_push(c & 0xFF)
                if c % 5 == 0:
                    md.out_pop()
                    md.verdict_pop()
                md.step(ui, uio)
            o, t = model_v1.Model.observe(ours), tag.observe()
            assert o == t, (c, {k: (o[k], t[k]) for k in o if o[k] != t[k]})
        assert ours.ran and not ours.crc_fail


def test_wrapper_without_bit_stuffing_sm_2_and_3_are_data():
    """C3 (bit stuffing) is dropped: in the chip's model (switches()) SHO / SHI with the reserved
    sm = 2 (stuff) and 3 act as plain data, also for the tap, BSC's `st` does nothing and U reads 0
    even after a run of equal bits. The tag's model (every switch on) does stuff: the control."""
    enc = refasm.encode_word

    def run(sw, sm, st):
        en = refmodel.V1Engine(1, 96, False, sw)
        prog = [enc("crcp", {"imm": 0x80, "hi": 1}), enc("bsc", {"tap": 1, "init": 1, "st": st}),
                enc("ldsr", {"imm": 0x01})] + [enc("sho", {"p": 0, "sm": sm})] * 8 + [enc("br", {"c": 10, "pa": 13}), enc("halt", {})]
        en.img[:len(prog)] = prog
        en.state = "running"
        for _ in range(len(prog) + 2):
            en.step(0, 0)
        return en.SRO, en.L, en.pc

    plain = run(refmodel.switches(), 0, 0)
    assert plain == (0xFF00, 0x8000, 12), "one 1 and seven 0s sent: odd parity; U = 0, so the BR falls to the HALT"
    for sm, st in ((2, 0), (3, 0), (0, 1), (2, 1), (3, 2)):
        assert run(refmodel.switches(), sm, st) == plain, (sm, st)
    assert run(refmodel.switches(99), 2, 1) != plain and run(refmodel.switches(99), 0, 1) != plain


def test_assembler_refuses_what_the_chip_does_not_have():
    """Bit stuffing (C3) on both engines and the CRC unit (C2) on the Referee are refused: the encodings
    exist and are harmless, but a program that relies on them would silently do something else.
    `allow_not_built` (tests only) assembles them to the same words as before."""
    stuffing = ["sho 0, stuff", "sho 0, msb, stuff", "shi 1, stuff", "bsc sho, zeros, can", "bsc shi, usb",
                "x: ju x", "x: jnu x", "x: br U, x", "x: br 11, x"]
    crc = ["crcp 0x80, hi", "bsc sho, zeros", "bsc off", "sho 0, crc", "x: jz x", "x: jnz x", "x: br 8, x"]
    for e, refused, fine in ((refasm.REFEREE, stuffing + crc, []), (refasm.PLAYER, stuffing, crc)):
        for src in refused:
            with pytest.raises(refasm.AsmError, match="not built" if src in stuffing else "no CRC unit"):
                refasm.Assembler(60e6, e).assemble(src)
            assert len(refasm.Assembler(60e6, e, allow_not_built=True).assemble(src)) == 1
        for src in fine + ["sho 0", "sho 0, msb", "shi 1", "x: jt x", "x: jnw x"]:
            assert len(refasm.Assembler(60e6, e).assemble(src)) == 1, src
    # a BR the layout expands (another page) is checked too, its inverted form included
    with pytest.raises(refasm.AsmError, match="no CRC unit"):
        refasm.Assembler(60e6, refasm.REFEREE).assemble("jz far\n" + "nop\n" * 10 + "far: halt")


def test_wrapper_jump_past_the_size_halts_with_pc_fault():
    """ISA-V1-DIFF 7, post-tag diff 3 (owner, 2 Dec): a TAKEN JMP / BR / LOOP whose target is at or
    above the engine's size halts as HALT does (pc stays on the jump, RC kept) and sets PC_FAULT
    (status bit 8); 'Q' e 2 (fault_clear) and a RUN clear it, the 'Q' e 0 clear does not. A jump
    that is not taken does nothing special."""
    enc = refasm.encode_word
    for jump, rc in ((enc("jmp", {"a": 100}), 0), (enc("loop", {"a": 127}), 3), (enc("br", {"c": 1, "pa": 96}), 0)):
        en = refmodel.V1Engine(1, 96, False, refmodel.switches())
        en.img[:4] = [enc("ldrc", {"imm": rc}), jump, enc("halt", {}), enc("halt", {})]
        en.state = "running"
        pcs = []
        for _ in range(3):
            en.step(0, 0)
            pcs.append(en.pc)
        assert pcs == [1, 1, 1] and en.state == "halted" and en.RC[0] == rc, (jump, pcs, en.state)
        assert en.status() >> 8 == 1
        en.status_clear()
        assert en.status() >> 8 == 1, "the 'Q' e 0 clear keeps PC_FAULT"
        en.fault_clear()
        assert en.status() >> 8 == 0
    # not taken: LOOP with RC = 0 and BR on a false flag fall through
    for jump in (enc("loop", {"a": 127}), enc("br", {"c": 0, "pa": 96})):  # (c 0: T, which is 0)
        en = refmodel.V1Engine(1, 96, False, refmodel.switches())
        en.img[:3] = [enc("nop", {}), jump, enc("halt", {})]
        en.state = "running"
        for _ in range(3):
            en.step(0, 0)
        assert en.state == "halted" and en.pc == 2 and en.pc_fault == 0, jump


def test_asm_v1_player_image_writes_zero_bounds_and_configuration():
    """ISA-V1-DIFF 7, post-tag diff 1: a Player image's words P..P+38 other than the pin mask are 0."""
    src = ".bound 0, min, 100ns\n.twin 0, 5, any\n.tshort 1, 9\nset 2, 1"
    for player in (False, True):
        a = asm_v1.Assembler(60e6, 96, player=player)
        img = a.image(a.assemble(src))
        assert img[96 + 32] == 1 << 2
        others = img[96:96 + 32] + img[96 + 33:]
        assert (any(others) if not player else others == [0] * 38), player

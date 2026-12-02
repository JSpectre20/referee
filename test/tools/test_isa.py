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
from refmodel import Model, verdict_rule  # noqa: E402

FW = ROOT / "firmware" / "engine"


def test_generated_files_are_up_to_date():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "isagen.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_opcodes_unique_and_reserved_unused():
    ops = [v["opcode"] for v in T.INSTR.values()]
    assert len(ops) == len(set(ops))
    assert not set(ops) & set(T.RESERVED_OPCODES)
    assert T.RESERVED_OPCODES == [0x18, 0x19, 0x1A, 0x1B]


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
    _, w = asm("x: jnc x\njt x\ntsget Y, 3, last\njudge 5, raw, nonpass\ntrig 2, fall")
    assert refasm.decode_word(w[0]) == ("br", {"c": T.ENUMS["c"]["nC"], "a": 0})
    assert refasm.decode_word(w[1]) == ("br", {"c": T.ENUMS["c"]["T"], "a": 0})
    assert refasm.decode_word(w[2]) == ("tsget", {"r": 1, "ch": 3, "e": 2})
    assert refasm.decode_word(w[3]) == ("judge", {"b": 5, "raw": 1, "push": 1})
    with pytest.raises(refasm.AsmError):
        asm("trig 0, last")


def test_bounds_two_sided_rounding():
    a, _ = asm(".bound 0, min, 100ns\n.bound 1, max, 600ns", clock=60e6)
    assert a.bounds[0] == (96, 0, 0)  # 6 cycles exactly = 96/16
    assert a.bounds[1] == (576, 0, 1)
    a, _ = asm(".bound 2, min, 600ns", clock=48e6)  # 28.8 cycles = 460.8/16
    assert a.bounds[2] == (460, 1, 0)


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
            assert 0 < len(words) <= 64, (f.name, clock)


def test_verdict_rule_is_sound_by_brute_force():
    """For |m - T| < 2 cycles and any true bound in [n_lo, n_lo + inexact/16]: PASS/VIOL never lie."""
    rng = random.Random(7)
    for _ in range(20000):
        n_lo = rng.randrange(0, 400)
        inexact = rng.randrange(2)
        n_true = Fraction(n_lo) + (Fraction(rng.randrange(1, 64), 64) if inexact else 0)  # in 1/16 cycle
        t = Fraction(rng.randrange(0, 64 * 40), 64)  # true interval, cycles
        m = int(t) + rng.choice([-1, 0, 1, 2])  # any m with |m - T| < 2
        if abs(m - t) >= 2:
            continue
        is_max = rng.randrange(2)
        v = verdict_rule(m, n_lo, inexact, is_max, invalid=False)
        meets = (t * 16 >= n_true) if not is_max else (t * 16 <= n_true)
        if v == "PASS":
            assert meets, (m, t, n_lo, inexact, is_max)
        if v == "VIOL":
            assert not meets, (m, t, n_lo, inexact, is_max)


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
    feed = [x for b in data for x in host.spread(b)] + [host.SPI_END]  # a host that keeps IN full
    edges, prev, cs_seen_low = [], None, False  # (cycle, SCK level after the edge) while CS low
    for c in range(400 + len(data) * 20 * cycles):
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
    P + 39 words. Targets stay below 64 (words 64.. by fall-through only)."""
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
    with pytest.raises(refasm.AsmError, match="beyond word 63"):
        refasm.Assembler(None, refasm.PLAYER).assemble("nop\n" * 64 + "x: nop\njmp x")
    with pytest.raises(refasm.AsmError, match="no bounds table"):
        refasm.Assembler(60e6, refasm.PLAYER).assemble(".bound 0, min, 100ns\nnop")
    with pytest.raises(refasm.AsmError, match=f"holds {pw}"):
        refasm.Assembler(None, refasm.PLAYER).assemble("nop\n" * (pw + 1))
    with pytest.raises(refasm.AsmError, match=f"holds {rw}"):
        refasm.Assembler(None, refasm.REFEREE).assemble("nop\n" * (rw + 1))
    b = refasm.Assembler(None, refasm.PLAYER)
    b.assemble("trig 0, rise\nwaits\njudge 0")
    assert sum("on the Player" in n for n in b.notes) == 3, "referee instructions are reported"


def test_model_player_semantics():
    """The model's Player: WAITS times out (T = 1) at the same cycle (counted from the
    start of execution) a Referee WAITS with no snapshot would, TSGET writes 0, TRIG / REL /
    JUDGE do nothing, S stays 0, the pc runs 63 -> 64 -> ... -> P-1 -> 0 on both engines,
    and the Player's RUN does not clear edge_ts `missed`. The RUN check takes 8 + P + 39
    cycles (format 5)."""
    head = "ldsr 0xAB\nldrc 5\ntsget X, 0, rise\ntrig 1, rise\nrel\njudge 0, raw\ntmon 20\nwaits\n"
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
        for _ in range(500):  # the check, then two passes through the program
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

# SPDX-License-Identifier: Apache-2.0
"""ARINC 429 high speed on the Player bench, logic side: two rails (A = HI, B = LO). The words are read
back by a decoder written here from ARINC 429 Part 1 (32 cells, label bit 1 = the label's most significant
bit, odd parity in bit 32, at least four NULL cells between words), and the contract judges the same
wires. sigrok has no ARINC 429 decoder. The decoder shares no code with the firmware or with `host()`."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, judged, player  # noqa: E402

HALF, CELL = 300, 600  # 60 MHz cycles: 5 us, 10 us


def word(label, sdi=0, data=0, ssm=0):
    """The 32-bit word as an integer, bit n of the specification at bit n - 1, odd parity in bit 32.
    The label is written in octal on the wire: its bit 1 (transmitted first) is the label's MSB."""
    rev = int(f"{label:08b}"[::-1], 2)
    w = rev | sdi << 8 | data << 10 | ssm << 29
    return w | (bin(w).count("1") % 2 == 0) << 31


def host(w):
    """8 bytes: four cells each, least significant pair first, A (HI) then B (LO)."""
    bits = [(w >> k) & 1 for k in range(32)]
    out = []
    for i in range(0, 32, 4):
        byte = 0
        for j, b in enumerate(bits[i:i + 4]):
            byte |= (1 << 2 * j) if b else (2 << 2 * j)
        out.append(byte)
    return out


def start(equ=None):
    b = Bench()
    b.net("a", pull=0)
    b.net("b", pull=0)
    e = player(b, "arinc429_tx.s", {"uio0": "a", "uio1": "b"}, {"uio0": "pp", "uio1": "pp"}, equ)
    b.run(1000)
    assert b.started() and b.wave("a")[-1] == b.wave("b")[-1] == 0
    return b, e


def transmit(words, equ=None, every=1200, burst=True):
    b, e = start(equ)
    e.host_every = every
    if burst:
        e.send([x for w in words for x in host(w)])
        b.run_until(lambda: len(e.out()) == len(words), len(words) * 40 * CELL + 8 * every)
    else:
        for w in words:
            n = len(e.out())
            e.send(host(w))
            b.run_until(lambda: len(e.out()) > n, 40 * CELL + 10 * every)
    assert e.out() == [0] * len(words)
    b.run(500)
    return b.wave("a")[1000:], b.wave("b")[1000:]


def pulses(wave):
    """[(rise, fall)] of one rail."""
    ts = [i for i in range(1, len(wave)) if wave[i] != wave[i - 1]]
    assert wave[0] == 0 and len(ts) % 2 == 0
    return list(zip(ts[::2], ts[1::2]))


def decode(a, b):
    """-> [32-bit words]. An exact check of THIS firmware's grid (stricter than Part 1, which allows X 4.75-5.25
    us and Y 9.75-10.25 us): each cell has exactly one rail active for 5 us, the cells of a word are 10 us apart,
    four NULL cells or more separate words, odd parity. Not a general conformance oracle: a legal 99.3 kbit/s
    word fails it. Label order is checked against the expected labels by the tests, not recovered from it."""
    cells = sorted([(r, f, 1) for r, f in pulses(a)] + [(r, f, 0) for r, f in pulses(b)])
    assert all(x[1] <= y[0] for x, y in zip(cells, cells[1:])), "both rails active at once"
    words, bits, last = [], [], None
    for rise, fall, bit in cells:
        assert abs(fall - rise - HALF) <= 1, (rise, fall)
        if last is not None and rise - last > CELL + HALF:
            assert len(bits) == 32 and rise - last >= 5 * CELL - 1, (len(bits), rise - last)
            words.append(bits)
            bits = []
        elif last is not None:
            assert abs(rise - last - CELL) <= 1, (rise, last)
        bits.append(bit)
        last = rise
    words.append(bits)
    out = []
    for bits in words:
        assert len(bits) == 32
        assert sum(bits) % 2 == 1, "parity"
        out.append(sum(v << k for k, v in enumerate(bits)))
    return out


def fields(w):
    label = int(f"{w & 0xFF:08b}"[::-1], 2)
    return label, (w >> 8) & 3, (w >> 10) & 0x7FFFF, (w >> 29) & 3


SPEC = [(0o310, 0, 0x12345, 3), (0o001, 1, 0, 0), (0o377, 3, 0x7FFFF, 1), (0o205, 2, 0x55555, 2), (0o100, 0, 0x2AAAA, 0)]
WORDS = [word(*f) for f in SPEC]


def test_words_decoded_and_judged():
    a, b = transmit(WORDS)
    got = decode(a, b)
    assert got == WORDS and [fields(w) for w in got] == SPEC
    # Label order on the wire: the first eight cells are the label's octal digits, most significant bit first.
    for w, (label, *_) in zip(got, SPEC):
        assert "".join(str(w >> k & 1) for k in range(8)) == f"{label:08b}"
    table = judged("arinc429", a, b)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    # The capture's first rise on each rail has no fall before it, and the first rail switch has no
    # earlier rise on the other rail: those few may be CAN'T TELL, nothing else.
    assert sum(v["CANT"] for v in table.values()) <= 4, table
    for rule in ("a_high_min", "a_high_max", "b_high_min", "b_high_max", "ab_bit_min", "ab_bit_max",
                 "ba_bit_min", "ba_bit_max"):
        assert table[rule]["PASS"] >= 5, (rule, table[rule])
    assert table["a_gap_min"]["PASS"] + table["b_gap_min"]["PASS"] >= 1, table


def test_word_gaps_cover_both_gap_rules():
    # A word ending in a one (parity) followed by one starting with a one: A ends and starts (a_gap);
    # a word ending in a zero followed by one starting with a zero: b_gap.
    ones = word(0o200, 0, 0, 0)          # label 0o200: bit 1 = 1
    if not ones >> 31:                   # make parity bit 32 a one
        ones = word(0o200, 1, 0, 0)
    zeros = word(0o001, 0, 1, 0)         # label bit 1 = 0
    assert ones & 1 and ones >> 31 and not zeros & 1
    zeros_end = zeros if not zeros >> 31 else word(0o001, 0, 3, 0)
    assert not zeros_end >> 31
    a, b = transmit([ones, ones, zeros_end, zeros_end])
    assert decode(a, b) == [ones, ones, zeros_end, zeros_end]
    table = judged("arinc429", a, b)
    assert table["a_gap_min"]["PASS"] >= 1 and table["b_gap_min"]["PASS"] >= 1, table
    assert all(v["VIOL"] == 0 for v in table.values()), table


def test_host_pauses_between_words():
    a, b = transmit(WORDS[:2], burst=False)  # each word only after the previous OUT byte
    assert decode(a, b) == WORDS[:2]


def test_host_slower_than_the_wire_is_reported():
    # Two bytes carry 8 cells (80 us): a host slower than one byte per 40 us falls behind inside a word.
    b, e = start()
    e.host_every = 3000
    e.send(host(WORDS[0]))
    b.run(40 * CELL + 8 * 3000)
    assert e.out() == [1]


def test_late_byte_reports_and_halts():
    b, e = start()
    e.host_every = 1200
    e.send(host(WORDS[0])[:3])           # the fourth byte never comes
    b.run(40 * CELL)
    assert e.out() == [1]
    a = b.wave("a")[1000:]
    assert a[-1] == 0 and b.wave("b")[-1] == 0
    assert len(pulses(a)) + len(pulses(b.wave("b")[1000:])) == 8  # the first SRO load: 8 cells


# Each rule near its limit, against an oracle written from Part 1's table (X 5 us +-5 %, Y 10 us +-2.5 %,
# gap 4 Y after the NULL half), at the nominal clock.
def null_cells(n):
    return [0] * (n * CELL)


def cells(bits, high=HALF, cell=CELL):
    a, b = [], []
    for bit in bits:
        a += ([1] * high if bit else [0] * high) + [0] * (cell - high)
        b += ([0] * high if bit else [1] * high) + [0] * (cell - high)
    return a, b


@pytest.mark.parametrize("rule,bits,high,cell,want", [
    ("a_high_min", [1, 0], 280, CELL, "VIOL"), ("a_high_max", [1, 0], 320, CELL, "VIOL"),
    ("b_high_min", [0, 1], 280, CELL, "VIOL"), ("b_high_max", [0, 1], 320, CELL, "VIOL"),
    ("ab_bit_min", [1, 0], HALF, 580, "VIOL"), ("ab_bit_max", [1, 0], HALF, 620, "VIOL"),
    ("ba_bit_min", [0, 1], HALF, 580, "VIOL"), ("ba_bit_max", [0, 1], HALF, 620, "VIOL"),
    ("a_high_min", [1, 0], HALF, CELL, "PASS"), ("ab_bit_max", [1, 0], HALF, CELL, "PASS"),
])
def test_one_cell_near_each_limit(rule, bits, high, cell, want):
    x_ns, y_ns = high / 0.06, cell / 0.06
    limit_ok = {"high_min": x_ns >= 4750, "high_max": x_ns <= 5250, "bit_min": y_ns >= 9750,
                "bit_max": y_ns <= 10250}[rule.split("_", 1)[1]]
    assert limit_ok == (want == "PASS")
    # lead-in: a full NULL word gap and one nominal cell of the other rail, so every edge is SEEN
    a0, b0 = cells([1 - bits[0]])
    a1, b1 = cells(bits, high, cell)
    a = null_cells(6) + a0 + a1 + null_cells(6)
    b = null_cells(6) + b0 + b1 + null_cells(6)
    counts = judged("arinc429", a, b)[rule]
    assert counts[want] >= 1 and counts["VIOL" if want == "PASS" else "PASS"] == 0, counts


@pytest.mark.parametrize("gap_cells,want", [(4, "VIOL"), (5, "PASS")])
def test_word_gap_limit(gap_cells, want):
    # NULL from the last fall to the next rise: the NULL half plus gap_cells - 1 cells plus... at 4 the
    # NULL lasts 5 + 30 us (< 43.5 us: VIOLATION), at 5: 45 us (PASS).
    end = cells([0, 1])
    nxt = cells([1, 0])
    a = null_cells(6) + end[0] + null_cells(gap_cells - 1) + nxt[0] + null_cells(6)
    b = null_cells(6) + end[1] + null_cells(gap_cells - 1) + nxt[1] + null_cells(6)
    counts = judged("arinc429", a, b)["a_gap_min"]
    assert counts[want] == 1 and sum(counts[k] for k in ("PASS", "VIOL", "CANT")) == 1, counts


def test_legal_extremes_are_not_accused():
    # X at its longest (5.25 us = 315), Y at its shortest (9.75 us = 585), and the shortest legal gap after the
    # last cell: NULL 4.5 us + four bit times of 9.75 us = 43.5 us (2610 cycles), all within Part 1's table.
    a, b = [0] * 3600, [0] * 3600
    for bit in [1, 0, 1, 1]:
        a += ([1] * 315 if bit else [0] * 315) + [0] * 270
        b += ([0] * 315 if bit else [1] * 315) + [0] * 270
    a += [0] * (2610 - 270)
    b += [0] * (2610 - 270)
    for bit in [1, 0]:
        a += ([1] * 315 if bit else [0] * 315) + [0] * 270
        b += ([0] * 315 if bit else [1] * 315) + [0] * 270
    table = judged("arinc429", a + [0] * 3600, b + [0] * 3600)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    assert table["a_gap_min"]["PASS"] + table["a_gap_min"]["CANT"] == 1, table


@pytest.mark.parametrize("equ,rule", [
    ({"HALF": 280}, "a_high_min"), ({"HALF": 320}, "b_high_max"), ({"CELL": 580}, "ab_bit_min"),
    ({"CELL": 620}, "ba_bit_max"), ({"GAP": 3 * 600}, "a_gap_min"),
])
def test_timing_mutants(equ, rule):
    ones = word(0o200, 1, 0, 0)
    w = [WORDS[0], WORDS[3], ones, ones]
    a, b = transmit(w, equ)
    assert judged("arinc429", a, b)[rule]["VIOL"] > 0


def test_parity_fault_is_caught_by_the_decoder_not_the_referee():
    bad = WORDS[0] ^ (1 << 31)
    a, b = transmit([bad])
    table = judged("arinc429", a, b)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    with pytest.raises(AssertionError, match="parity"):
        decode(a, b)

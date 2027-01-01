# SPDX-License-Identifier: Apache-2.0
"""SAE J1850 VPW on the Player bench, logic side. The frames are read back by a decoder written here from
SAE J1850 (MAY2001) 8.6.2.1 Figure 14 and 9.3.3.1: symbols by level and length (passive short = 0, passive long
= 1, active short = 1, active long = 0), SOF, EOD / EOF / IFS, and the CRC-8 (CRC-8/SAE-J1850), computed here bit by bit from
its definition; the firmware gets its CRC from the CRC unit. sigrok's upstream `sae_j1850_vpw` decoder (not in the
installed release) also reads these waveforms; the tests here do not depend on it."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, judged, player  # noqa: E402

US = 60  # cycles per microsecond at 60 MHz
SHORT, LONG, SOF = 64 * US, 128 * US, 200 * US


def crc8(data):
    """CRC-8/SAE-J1850: polynomial 0x1D, initial 0xFF, final XOR 0xFF, MSB first."""
    c = 0xFF
    for byte in data:
        for k in range(7, -1, -1):
            top = (c >> 7) ^ ((byte >> k) & 1)
            c = ((c << 1) & 0xFF) ^ (0x1D if top else 0)
    return c ^ 0xFF


def test_crc_reference_value():
    assert crc8(b"123456789") == 0x4B  # the catalogue's check value for CRC-8/SAE-J1850


@pytest.mark.parametrize("data,crc", [
    ("00000000", 0x59), ("F20183", 0x37), ("0FAA0055", 0x79), ("00FF5511", 0xB8),
    ("332255AABBCCDDEEFF", 0xCB), ("926B55", 0x8C), ("FFFFFFFF", 0x74),
])
def test_crc_published_examples(data, crc):
    # the published SAE J1850 CRC-8 examples (SAE J1850 Table 1; the same values in AUTOSAR's CRC library)
    assert crc8(bytes.fromhex(data)) == crc


def test_literal_symbol_widths_of_a_published_example():
    """No decoder: the widths on the wire for SAE Table 1's F2 01 83 37, against Figure 14 written out by hand.
    F2 = 11110010: 1 passive long, 1 active short, 1 passive long, 1 active short, 0 passive short, 0 active long,
    1 passive long, 0 active long."""
    w = transmit([bytes.fromhex("F20183")])
    lv = levels(w)
    assert lv[1] == (1, SOF)
    want = [128, 64, 128, 64, 64, 128, 128, 128]
    assert [n // US for _, n in lv[2:10]] == want and [lvl for lvl, _ in lv[2:10]] == [0, 1] * 4
    bits = [b for byte in bytes.fromhex("F2018337") for b in map(int, f"{byte:08b}")]
    for k, (level, n) in enumerate(lv[2:2 + 32]):
        assert level == k % 2
        assert n == (LONG if (bits[k] == 1) == (level == 0) else SHORT), (k, level, n)  # CRC symbols too
    assert lv[2 + 32][0] == 0 and lv[2 + 32][1] >= 300 * US


@pytest.mark.parametrize("gap_us,ok", [(279, False), (280, True), (290, True), (299, True), (300, True)])
def test_ifs_boundary_in_the_decoder(gap_us, ok):
    # two frames spliced with a passive gap: Table 5 Tv6 makes 280 us the minimum
    one = transmit([bytes.fromhex("A5")])
    lv = levels(one)
    frame = [lvl for lvl, n in lv[1:-1] for _ in range(n)]  # SOF .. last symbol
    w = [0] * 1000 + frame + [0] * (gap_us * US) + frame + [0] * (400 * US)
    if ok:
        assert decode(w) == [bytes.fromhex("A5") + bytes([crc8(b"\xa5")])] * 2
    else:
        with pytest.raises(AssertionError):
            decode(w)


def test_lengths_outside_the_message_limit_are_refused():
    with pytest.raises(AssertionError):
        host(b"")
    with pytest.raises(AssertionError):
        host(bytes(12))


def symbols(data):
    """An encoder written here from Figure 14, for the decoder's own limits: SOF, then one level per bit."""
    w = [0] * (300 * US) + [1] * SOF
    for k, bit in enumerate(b for byte in data for b in map(int, f"{byte:08b}")):
        level = 0 if k % 2 == 0 else 1
        w += [level] * (LONG if (bit == 1) == (level == 0) else SHORT)
    return w + [0] * (300 * US)


@pytest.mark.parametrize("n,ok", [(1, False), (2, True), (12, True), (13, False)])
def test_the_decoder_refuses_messages_outside_2_to_12_bytes(n, ok):
    body = bytes(range(0x11, 0x11 + n - 1))
    w = symbols(body + bytes([crc8(body)]))
    if ok:
        assert decode(w) == [body + bytes([crc8(body)])]
    else:
        with pytest.raises(AssertionError, match="length"):
            decode(w)


def start(equ=None):
    b = Bench()
    b.net("tx", pull=0)
    b.net("tag", pull=0)
    e = player(b, "j1850vpw_tx.s", {"uio0": "tx", "uio1": "tag"}, {"uio0": "pp", "uio1": "pp"}, equ)
    b.run(1000)
    assert b.started() and b.wave("tx")[-1] == 0
    return b, e


def host(frame):
    """(byte, last-flag) pairs. A VPW message is at most 12 bytes (9.2.2): 1 to 11 here plus the Player's CRC."""
    assert 1 <= len(frame) <= 11, "1 to 11 bytes before the CRC"
    out = []
    for i, byte in enumerate(frame):
        out += [byte, int(i == len(frame) - 1)]
    return out


def transmit(frames, equ=None, every=1200):
    b, e = start(equ)
    e.host_every = every
    e.send([x for f in frames for x in host(f)])
    b.run_until(lambda: len(e.out()) == len(frames), sum(16 * LONG * len(f) for f in frames) + 40000 * len(frames))
    assert e.out() == [0] * len(frames)
    b.run(1000)
    return b.wave("tx")[1000:]


def levels(wave):
    """[(level, cycles)] of the closed levels, the leading passive first."""
    ts = [0] + [i for i in range(1, len(wave)) if wave[i] != wave[i - 1]] + [len(wave)]
    return [(wave[a], b - a) for a, b in zip(ts, ts[1:])]


def decode(wave):
    """-> [bytes of each frame, CRC included]; asserts the symbol shapes, the CRC, EOD + EOF + IFS."""
    lv = levels(wave)
    assert lv[0][0] == 0 and lv[-1][0] == 0
    frames, k = [], 1
    while k < len(lv):
        level, n = lv[k]
        assert level == 1 and 182 * US <= n <= 218 * US, ("SOF", k, n)
        bits = []
        k += 1
        while True:
            level, n = lv[k]
            if level == 0 and n >= 280 * US:
                break  # EOD, EOF and IFS: passive 280 us or more (Table 5 Tv6: IFS 280 us minimum)
            assert 49 * US <= n <= 79 * US or 112 * US <= n <= 145 * US, ("symbol", k, level, n)
            longer = n > 96 * US
            bits.append(int(not longer) if level else int(longer))  # Figure 14: active short and passive long are 1
            k += 1
        assert lv[k][1] >= 280 * US or k == len(lv) - 1, ("IFS", lv[k])
        k += 1
        assert len(bits) % 8 == 0 and 2 <= len(bits) // 8 <= 12, ("length", len(bits))
        data = bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))
        assert crc8(data[:-1]) == data[-1], f"CRC of {data[:-1].hex()}: {data[-1]:#04x}"
        frames.append(data)
    return frames


def check_grid(wave):
    """The firmware's own grid (stricter than the standard): every symbol exactly 64 or 128 us, every SOF exactly
    200 us, and 300 us or more of passive between frames."""
    for level, n in levels(wave)[1:-1]:
        assert n in (SHORT, LONG, SOF) or (level == 0 and n >= 300 * US), (level, n)


FRAMES = [bytes.fromhex("686AF10100"), bytes.fromhex("486B10410C1AF8"), bytes([0xFF] * 4),
          bytes([0x00] * 3), bytes.fromhex("A55A")]


def test_frames_decoded_and_judged():
    w = transmit(FRAMES)
    check_grid(w)
    assert decode(w) == [f + bytes([crc8(f)]) for f in FRAMES]
    table = judged("j1850vpw", w)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    for rule in ("active_min", "active_short_max", "active_long_min", "active_max", "passive_min",
                 "passive_short_max", "passive_long_min"):
        assert table[rule]["PASS"] >= 5, (rule, table[rule])
    # Only the passive before each SOF (the IFS, longer than the range, or the first, with no fall
    # before it) may be CAN'T TELL.
    assert table["passive_min"]["CANT"] <= len(FRAMES) and table["passive_long_min"]["CANT"] <= len(FRAMES), table
    assert sum(table[r]["CANT"] for r in ("active_min", "active_short_max", "active_long_min", "active_max")) == 0, table


def test_late_byte_reports_and_halts_without_a_runt():
    b, e = start()
    e.host_every = 1200
    e.send([0x68, 0])  # the second byte never comes
    b.run(SOF + 9 * LONG)
    assert e.out() == [1]
    w = b.wave("tx")[1000:]
    assert w[-1] == 0
    for level, n in levels(w)[1:-1]:
        assert n in (SHORT, LONG, SOF), (level, n)  # the symbol in progress ends whole
    table = judged("j1850vpw", w)
    assert all(v["VIOL"] == 0 for v in table.values()), table


# Each rule near its limit, against an oracle written from Table 5 (short 49-79, long 112-145, SOF 182-218
# us), at the nominal clock.
def wave_of(active, passive):
    """A passive lead-in of 100 us, then SOF, then the levels; each level after the SOF is (level, us)."""
    w = [0] * (100 * US) + [1] * SOF
    for level, us in active + passive:
        w += [level] * round(us * US)
    return w + [0] * (300 * US)


@pytest.mark.parametrize("rule,seq,want", [
    ("passive_min", [(0, 47), (1, 64)], "VIOL"), ("passive_min", [(0, 64), (1, 64)], "PASS"),
    ("passive_short_max", [(0, 81), (1, 64)], "VIOL"), ("passive_short_max", [(0, 64), (1, 64)], "PASS"),
    ("passive_long_min", [(0, 110), (1, 64)], "VIOL"), ("passive_long_min", [(0, 128), (1, 64)], "PASS"),
    ("active_min", [(0, 64), (1, 47), (0, 64), (1, 64)], "VIOL"),
    ("active_short_max", [(0, 64), (1, 81), (0, 64), (1, 64)], "VIOL"),
    ("active_long_min", [(0, 64), (1, 110), (0, 64), (1, 64)], "VIOL"),
    ("active_max", [(0, 64), (1, 64)], "PASS"),
])
def test_one_level_near_each_limit(rule, seq, want):
    w = wave_of(seq, [])
    counts = judged("j1850vpw", w)[rule]
    assert counts[want] >= 1, counts
    if want == "VIOL":
        assert counts["VIOL"] == 1, counts  # only the level under test
    else:
        assert counts["VIOL"] == 0, counts


def test_sof_too_long_is_a_violation_and_a_break_is_not():
    long_sof = [0] * (100 * US) + [1] * (225 * US) + [0] * (64 * US) + [1] * (64 * US) + [0] * (300 * US)
    assert judged("j1850vpw", long_sof)["active_max"]["VIOL"] == 1
    brk = [0] * (100 * US) + [1] * (300 * US) + [0] * (64 * US) + [1] * (64 * US) + [0] * (300 * US)
    counts = judged("j1850vpw", brk)
    assert all(v["VIOL"] == 0 for v in counts.values()), counts  # a legal break is beyond the range


@pytest.mark.parametrize("equ,rule", [
    ({"SHORTK": 179}, "passive_min"), ({"SHORTK": 299}, "active_short_max"),
    ({"LONGK": 409}, "active_long_min"), ({"SOFK": 839}, "active_max"), ({"SHORTK": 179}, "active_min"),
    ({"SHORTK": 299}, "passive_short_max"), ({"LONGK": 409}, "passive_long_min"),
])
def test_timing_mutants(equ, rule):
    w = transmit(FRAMES[:2], equ)
    assert judged("j1850vpw", w)[rule]["VIOL"] > 0


def test_crc_mutant_is_caught_by_the_decoder_not_the_referee():
    w = transmit(FRAMES[:2], {"POLYHI": 0x1C})
    table = judged("j1850vpw", w)
    assert all(v["VIOL"] == 0 for v in table.values()), table
    with pytest.raises(AssertionError, match="CRC"):
        decode(w)

# SPDX-License-Identifier: Apache-2.0
"""SENT fast channel. Six data nibbles, recommended CRC, no pause pulse."""

from fractions import Fraction
from functools import lru_cache

import pytest

from protocol_bench import ROOT, Bench, capture, contract, player


def frame(status, data):
    """Host framing. Microchip DS70005145B section 4.2, Example 4-1."""
    assert len(data) == 6 and all(0 <= n < 16 for n in [status, *data])
    table = (0, 13, 7, 10, 14, 3, 9, 4, 1, 12, 6, 11, 15, 2, 8, 5)
    crc = 5
    for n in data:
        crc = table[crc] ^ n
    return [status, *data, table[crc]]


def edges(w):
    return [i for i in range(1, len(w)) if w[i] != w[i - 1]]


def decode(w):
    """Independent 60 MHz receiver. Only sampled pin levels enter here.

    Recover the tick from each sync (Freescale AN4852 section 2.1).
    Require a quarter-tick residual or less on this bench. Check successive
    syncs per Microchip DS70005145B p. 15. Divide the entire augmented
    data word by x^4 + x^3 + x^2 + 1 independently of the host table.
    """
    assert w[0] == w[-1] == 1
    a = edges(w)
    falls, rises = a[::2], a[1::2]
    assert len(falls) == len(rises) >= 10 and (len(falls) - 1) % 9 == 0, "framing"
    result = []
    previous = None
    for i in range(0, len(falls) - 1, 9):
        sync = falls[i + 1] - falls[i]
        tick = Fraction(sync, 56)
        assert 144 <= tick <= 216, "sync outside 3 us +/-20%"
        if previous is not None:
            assert 64 * abs(sync - previous) <= previous, "sync drift"
        previous = sync
        assert all(rises[j] - falls[j] >= 5 * tick for j in range(i, i + 9)), "short low"
        values = []
        for j in range(i + 1, i + 9):
            ticks = (falls[j + 1] - falls[j]) / tick
            n = round(ticks) - 12
            assert 0 <= n <= 15 and abs(ticks - 12 - n) <= Fraction(1, 4), "nibble period"
            values.append(n)
        remainder = 5
        for n in values[1:-1]:
            remainder = (remainder << 4) | n
        remainder <<= 4
        while remainder >= 16:
            remainder ^= 0x1d << (remainder.bit_length() - 5)
        assert remainder == values[-1], "CRC"
        result.append((values[0], values[1:-1]))
    return result


def transmit(stream, replies=1, equ=None):
    b = Bench()
    b.net("tx", pull=1)
    e = player(b, "sent_tx.s", {"uio0": "tx"}, {"uio0": "pp"}, equ)
    assert e.words <= 96
    e.host_every = 1200
    e.send(stream)
    b.run_until(lambda: len(e.out()) == replies, 60000 * replies)
    b.run(300)
    return b.wave("tx"), e


@lru_cache(None)
def program():
    return contract.Program(contract.Contract((ROOT / "contracts/sent.yaml").read_text()), words=112)


def judge(w):
    rows, lost = capture.judge(program(), [w])
    assert lost == 0
    return [(r, t, v) for r, t, v, _ in rows]


def check_grid(w, stream):
    """Stronger transmitter invariant than the calibrated receiver requires."""
    a = edges(w)
    periods = []
    for i in range(0, len(stream), 8):
        periods.append(56)
        periods.extend(12 + n for n in stream[i:i + 8])
    assert [y - x for x, y in zip(a[::2], a[2::2])] == [180 * n for n in periods]
    assert [y - x for x, y in zip(a[::2], a[1::2])] == [1080] * (len(periods) + 1)


@pytest.mark.parametrize("status,data,crc", [
    (0, [0] * 6, 5), (15, [15] * 6, 10), (0, [0, 0, 0, 1, 1, 0], 0),
    (3, [1, 2, 3, 4, 5, 6], 2)])
def test_transmit(status, data, crc):
    stream = frame(status, data)
    assert stream[-1] == crc
    w, e = transmit(stream)
    assert e.out() == [0]
    assert decode(w) == [(status, data)]
    check_grid(w, stream)
    expected = []
    for i, ticks in enumerate([56] + [12 + n for n in stream]):
        kind = "sync" if i == 0 else "nibble"
        expected.extend([("low_min", 1080), ("low_max", 1080),
                         (kind + "_high_min", (ticks - 6) * 180),
                         (kind + "_high_max", (ticks - 6) * 180)])
    expected.extend([("low_min", 1080), ("low_max", 1080)])  # CRC closing edge starts another low
    assert judge(w) == [(name, t, "PASS") for name, t in expected]


def test_continuous_all_values():
    frames = [(0, [1, 2, 3, 4, 5, 6]), (7, [8, 9, 10, 11, 12, 13]), (14, [15] * 6)]
    stream = [n for s, d in frames for n in frame(s, d)]
    w, e = transmit(stream, len(frames))
    assert e.out() == [0] * len(frames)
    assert decode(w) == frames
    check_grid(w, stream)


@pytest.mark.parametrize("stream", [[1], [1, 2, 3, 4, 5, 6, 7], [16], [0, 255]])
def test_incomplete_or_invalid(stream):
    w, e = transmit(stream)
    assert e.out() == [1] and e.model.state == "halted" and w[-1] == 1
    with pytest.raises(AssertionError, match="framing"):
        decode(w)


@pytest.mark.parametrize("tick", [144, 216])
def test_receiver_recalibrates(tick):
    # Slow and fast sensors can decode correctly outside our fixed TX profile.
    data = [15, 0, 9, 10, 2, 8]
    w, e = transmit(frame(1, data), equ={"TICK": tick})
    assert e.out() == [0] and decode(w) == [(1, data)]
    rule = "low_min" if tick < 180 else "low_max"
    assert any(r == rule and v == "VIOL" for r, _, v in judge(w))


def test_receiver_detects_sync_drift():
    w, _ = transmit(frame(0, [0] * 6) * 2, replies=2)
    end = edges(w)[20]  # fall ending the second sync
    # 158 clocks exceeds 10080/64, still less than a full tick.
    with pytest.raises(AssertionError, match="sync drift"):
        decode(w[:end] + [1] * 158 + w[end:])


def test_checksum_is_separate_from_timing():
    stream = frame(2, [0] * 6)
    stream[-1] ^= 1
    w, e = transmit(stream)
    assert e.out() == [0]
    rows = judge(w)
    assert len(rows) == 38 and all(v == "PASS" for _, _, v in rows)
    with pytest.raises(AssertionError, match="CRC"):
        decode(w)


@pytest.mark.parametrize("equ,rule,count", [
    ({"LOW": "4*TICK"}, "low_min", 10),
    ({"BASE": "11*TICK"}, "nibble_high_min", 7),
    ({"SYNC": "57*TICK"}, "sync_high_max", 1)])
def test_bad_firmware(equ, rule, count):
    w, e = transmit(frame(0, [0] * 6), equ=equ)
    assert e.out() == [0]
    assert sum(r == rule and v == "VIOL" for r, _, v in judge(w)) == count
    if rule != "sync_high_max":
        with pytest.raises(AssertionError, match="short low|nibble period"):
            decode(w)


# Adjacent clocks straddling the first decisive violation. Isolate one
# level and check its closing edge, including the exact measured width.
@pytest.mark.parametrize("rule,limit,step", [
    ("low_min", 1044, -3), ("low_max", 1116, 5),
    ("nibble_high_min", 1044, -5), ("nibble_high_max", 3816, 4),
    ("sync_high_min", 8964, -6), ("sync_high_max", 9036, 4)])
def test_band(rule, limit, step):
    level = int(not rule.startswith("low"))
    pad = [1 - level] * 200
    for offset, want in [(step, "VIOL"), (step + (1 if step < 0 else -1), "CANT")]:
        width = limit + offset
        rows = judge(pad + [level] * width + pad)
        assert [(m, v) for r, m, v in rows if r == rule] == [(width, want)]

# SPDX-License-Identifier: Apache-2.0
"""CAN 2.0A firmware (spike/firmware/can_tx.s, can_rx.s) against CAN devices written from the
protocol (spike/bench.py: CanTx, CanRx: CRC-15 from ISO 11898-1's pseudo-code, stuffing, ACK), on an
open-drain bus (dominant = 0, wired-AND). Random identifiers and data (0-8 bytes), fixed seeds.
Negative controls: a wrong CRC and a missing stuff bit must be reported and not acknowledged."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import Bench, CanRx, CanTx  # noqa: E402

BIT = 120  # cycles per bit (500 kbit/s at 60 MHz), as the .equ in both programs
# The transmitter's edges may be late by the instructions between a bit's slot and its `sho` (up to
# 7 cycles at a data-byte boundary): the devices accept up to one time quantum of a 16-quantum bit
# (6.25%), the smallest resynchronization jump width a CAN controller is configured with.
TOL = BIT / 16


def frames(seed, n):
    rng = random.Random(seed)
    out = [(rng.randrange(2048), [rng.randrange(256) for _ in range(rng.randrange(9))]) for _ in range(n - 2)]
    return out + [(0, [0, 0, 0, 0]), (0x7FF, [0xFF] * 8)]   # long runs: many stuff bits


def host_bytes(ident, data):
    dlc = len(data)
    h = [ident >> 3, ((ident & 7) << 5) | (dlc >> 2), (dlc & 3) << 6]
    for d in data:
        h += [0x01, d]
    return h + [0x00]


def decode_rx(out):
    """OUT bytes of can_rx.s -> [(bytes of the frame, status)]: 0x01 tags a byte; anything else ends
    the frame."""
    res, cur, i = [], [], 0
    while i < len(out):
        if out[i] == 0x01:
            cur.append(out[i + 1])
            i += 2
        else:
            res.append((cur, out[i]))
            cur, i = [], i + 1
    assert not cur, "a frame without its status byte"
    return res


def rx_frames(out):
    """-> [((ident, data), status)] for the frames that got their three header bytes."""
    res = []
    for b, st in decode_rx(out):
        ident = ((b[0] << 3) | (b[1] >> 5)) if len(b) >= 2 else None
        res.append(((ident, b[3:]) if len(b) >= 3 else None, st))
    return res


# The CAN RX (125 words since B was dropped on 18 Nov) needs more than v1's 96-word Player and the
# CRC unit the 128-word Referee lacks: it is kept, on a 128-word model Player, as C3's second user in
# the model only (ISA-V1-DIFF 2.B, 2.C3).
CAN_RX_WORDS = 128


def test_can_tx_frames_to_a_can_receiver():
    b = Bench()
    b.net("can", pull=1)
    e = b.engine("A", {"uio0": "can"}).load("can_tx.s", {"uio0": "od"})
    rx = b.add(CanRx("can", BIT, tol=TOL))
    fr = frames(50, 10)
    b.run(2000)
    for ident, data in fr:
        e.send(host_bytes(ident, data))
    b.run_until(lambda: len(e.out()) == len(fr), 200 * BIT * len(fr))
    assert rx.errors == []
    assert rx.frames == fr
    assert e.out() == [0x00] * len(fr)
    assert e.words <= 96  # fits the v1 Player


def test_can_tx_without_a_receiver_reports_no_ack():
    b = Bench()
    b.net("can", pull=1)
    e = b.engine("A", {"uio0": "can"}).load("can_tx.s", {"uio0": "od"})
    rx = b.add(CanRx("can", BIT, ack=False, tol=TOL))
    b.run(2000)
    e.send(host_bytes(0x123, [1, 2, 3]))
    b.run_until(lambda: len(e.out()) == 1, 200 * BIT)
    assert rx.frames == [(0x123, [1, 2, 3])] and e.out() == [0x01]


def rx_bench(fr, faults=None):
    b = Bench()
    b.net("can", pull=1)
    e = b.engine("B", {"uio1": "can"}, words=CAN_RX_WORDS).load("can_rx.s", {"uio1": "od"})
    tx = b.add(CanTx("can", BIT, gap=3 * BIT, start=3000))
    for k, (ident, data) in enumerate(fr):
        tx.send(ident, data, (faults or {}).get(k))
    b.run_until(tx.idle, 200 * BIT * len(fr))
    b.run(20 * BIT)
    return e, tx


def test_can_rx_frames_from_a_can_transmitter():
    fr = frames(51, 10)
    e, tx = rx_bench(fr)
    assert rx_frames(e.out()) == [(f, 0x00) for f in fr]
    assert all(len(b) == 3 + len(f[1]) for (b, _), f in zip(decode_rx(e.out()), fr))
    assert tx.acks == [True] * len(fr)
    assert e.words <= CAN_RX_WORDS and e.words > 96  # NOT a v1 program: more than the 96-word Player


def test_negative_control_can_rx_crc_and_stuff_errors():
    fr = [(0x155, [1, 2]), (0x2AA, [3, 4, 5]), (0x000, [0, 0]), (0x0F0, [7])]
    e, tx = rx_bench(fr, {1: "crc", 2: "stuff"})
    got = rx_frames(e.out())
    assert [s for _, s in got] == [0x00, 0x03, 0x02, 0x00], e.out()   # good, CRC error, stuff error, good
    assert got[0][0] == fr[0] and got[3][0] == fr[3]
    assert tx.acks == [True, False, False, True]


def test_two_engines_can_tx_to_can_rx():
    b = Bench()
    b.net("can", pull=1)
    a = b.engine("A", {"uio0": "can"}).load("can_tx.s", {"uio0": "od"})
    r = b.engine("B", {"uio1": "can"}, words=CAN_RX_WORDS).load("can_rx.s", {"uio1": "od"})
    mon = b.add(CanRx("can", BIT, ack=False, tol=TOL))       # watches, never acknowledges
    fr = frames(52, 8)
    b.run(2000)
    for ident, data in fr:
        a.send(host_bytes(ident, data))
    b.run_until(lambda: len(a.out()) == len(fr), 200 * BIT * len(fr))
    b.run(20 * BIT)
    assert mon.errors == [] and mon.frames == fr
    assert a.out() == [0x00] * len(fr)                  # acknowledged by engine B
    assert rx_frames(r.out()) == [(f, 0x00) for f in fr]

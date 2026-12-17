# SPDX-License-Identifier: Apache-2.0
"""CAN: the Player's transmitter (firmware/protocols/can_tx.s) on the reference model, against a CAN node
written from the protocol (spike/bench.py), judged by the contract contracts/can_500k.yaml and read by
sigrok's CAN decoder."""

import random
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402
from bench import CanRx, CanTx, Device, can_crc15, can_stuff  # noqa: E402

BIT = 120
GRID = 0.5  # cycles an edge may be off the bit grid: none
OK, NOACK, LOST, LATE = 0, 1, 2, 3


def msb(v, n):
    return [(v >> (n - 1 - i)) & 1 for i in range(n)]


def header(ident, dlc, ext=False, rtr=False):
    """SOF to DLC, from the Bosch specification's frame formats (2.0A; 2.0B with SRR = IDE = 1)."""
    if ext:
        return [0] + msb(ident >> 18, 11) + [1, 1] + msb(ident & 0x3FFFF, 18) + [int(rtr), 0, 0] + msb(dlc, 4)
    return [0] + msb(ident, 11) + [int(rtr), 0, 0] + msb(dlc, 4)


def body(ident, data, ext=False, rtr=False):
    return header(ident, len(data), ext, rtr) + ([] if rtr else [b for x in data for b in msb(x, 8)])


def host_bytes(*frame, **kw):
    bits = body(*frame, **kw)
    k = len(bits) % 8
    packed = [int("".join(map(str, g)), 2) for g in [bits[:k] + [0] * (8 - k)] + [bits[i:i + 8] for i in range(k, len(bits), 8)]]
    return [len(packed) - 1, {3: 0x1F, 7: 0x01}[k]] + packed


def frames(seed, n):
    rng = random.Random(seed)
    out = [(rng.randrange(2048), [rng.randrange(256) for _ in range(rng.randrange(9))]) for _ in range(n - 3)]
    return out + [(0, [0] * 4), (0x7FF, [0xFF] * 8), (0x078, [0x3C, 0x1E, 0x0F, 0x87])]  # runs of 4, 5 and more


def bus(equ=None, program="can_tx.s", settle=2000):
    b = Bench()
    b.net("can", pull=1)
    e = player(b, program, {"uio0": "can", "uio1": "s"}, {"uio0": "od", "uio1": "pp"}, equ)
    b.run(settle)
    return b, e


def finish(b, e, n, bit=BIT):
    b.run_until(lambda: len(e.out()) >= n, 200 * bit * n)
    b.run(14 * bit)


def violations(table):
    return {r: k["VIOL"] for r, k in table.items() if k["VIOL"]}


def decoded(wave, rate=500_000):
    """sigrok's view: [(identifier, [data bytes], acknowledged)]."""
    out = []
    for line in sigrok(f"can:can_rx=CAN:nominal_bitrate={rate}", "can", {"CAN": wave}, every=3 if rate > 500_000 else 6):
        line = line.split(": ", 1)[1]
        assert "rror" not in line and "must be" not in line, line
        if line.startswith("Start of frame"):
            out.append([None, [], None])
        elif m := re.match(r"(?:Full )?[Ii]dentifier: \d+ \(0x([0-9a-f]+)\)", line):
            out[-1][0] = int(m[1], 16)
        elif m := re.match(r"Data byte \d+: 0x([0-9a-f]+)", line):
            out[-1][1].append(int(m[1], 16))
        elif line.startswith("ACK slot"):
            out[-1][2] = line == "ACK slot: ACK"
    return [tuple(f) for f in out]


def test_frames_to_a_can_node_judged_and_decoded():
    b, e = bus()
    node = b.add(CanRx("can", BIT, tol=GRID))
    fr = frames(60, 10)
    for f in fr:
        e.send(host_bytes(*f))
    finish(b, e, len(fr))
    assert node.errors == [] and node.frames == fr
    assert e.out() == [OK] * len(fr)
    t = judged("can_500k", b.wave("can"))
    assert not violations(t) and all(t[r]["PASS"] > 5 and t[r]["CANT"] == 0 for r in t), t
    if have_sigrok():
        assert decoded(b.wave("can")) == [(i, d, True) for i, d in fr]


def test_the_crc_is_cans():
    """The published check value of CRC-15/CAN (the nine digits "123456789"): the node model, the expected
    bits and the program's polynomial do not only agree with each other."""
    assert can_crc15([b for ch in b"123456789" for b in msb(ch, 8)]) == 0x059E


def test_every_length():
    b, e = bus()
    node = b.add(CanRx("can", BIT, tol=GRID))
    fr = [(0x2AA + n, list(range(1, n + 1))) for n in range(9)]
    for f in fr:
        e.send(host_bytes(*f))
    finish(b, e, len(fr))
    assert node.errors == [] and node.frames == fr and e.out() == [OK] * len(fr)


def test_extended_and_remote_frames():
    """2.0B and remote frames: the node model knows only 2.0A data frames, so the expected bits are built
    here (the header above, the CRC and stuffing of spike/bench.py) and sigrok reads them too."""
    fr = [((0x1ABCDEF5, [0xDE, 0xAD]), dict(ext=True)), ((0, [0] * 8), dict(ext=True)), ((0x1FFFFFFF, []), dict(ext=True)),
          ((0x2A5, []), dict(rtr=True)), ((0x0F0F0F0F, [0x69] * 7), dict(ext=True))]
    b, e = bus()
    for f, kw in fr:
        e.send(host_bytes(*f, **kw))
    finish(b, e, len(fr))
    assert e.out() == [NOACK] * len(fr)
    w, at = b.wave("can"), 2000
    for f, kw in fr:
        bits = body(*f, **kw)
        sent = can_stuff(bits + msb(can_crc15(bits), 15)) + [1] * 10
        at = next(c for c in range(at, len(w)) if w[c] == 0)
        assert [w[at + k * BIT + off] for k in range(len(sent)) for off in (0, BIT - 1)] == [x for x in sent for _ in (0, 1)]
        at += len(sent) * BIT
    assert not violations(judged("can_500k", w))
    if have_sigrok():
        assert [i for i, _, _ in decoded(w)] == [f[0] for f, _ in fr]


@pytest.mark.parametrize("bit", [60, 96, 240, 480])  # 1 Mbit/s, 625, 250 and 125 kbit/s
def test_other_bit_rates(bit):
    b, e = bus({"BIT": bit})
    node = b.add(CanRx("can", bit, tol=GRID))
    fr = frames(61, 5)
    for f in fr:
        e.send(host_bytes(*f))
    finish(b, e, len(fr), bit)
    assert node.errors == [] and node.frames == fr and e.out() == [OK] * len(fr)


class Rival(Device):
    """Another CAN node with a frame to send. It starts at cycle `start`, keeps its own bit grid (it does
    not join ours), checks every bit at its sample point, and gives way like any node: `won` says how it
    went. start None: one cycle after it sees our start bit."""

    def __init__(self, net, ident, data, start=None):
        super().__init__()
        bits = body(ident, data)
        self.net, self.bits, self.t0, self.prev = net, can_stuff(bits + msb(can_crc15(bits), 15)), start, 1
        self.won = None

    def drive(self, c):
        k = -1 if self.t0 is None or self.won is False else (c - self.t0) // BIT
        return {self.net: 0 if 0 <= k < len(self.bits) and self.bits[k] == 0 else None}

    def sample(self, c, lv):
        if self.t0 is None and self.prev == 1 and lv[self.net] == 0:
            self.t0 = c
        self.prev = lv[self.net]
        if self.t0 is not None and self.won is None and (c - self.t0) % BIT == BIT * 7 // 10:
            k = (c - self.t0) // BIT
            if 0 <= k < len(self.bits) and self.bits[k] == 1 and lv[self.net] == 0:
                self.won = False
            elif k == len(self.bits):
                self.won = True


@pytest.mark.parametrize("mine, rival", [(0x555, 0x554), (0x7FF, 0x000), (0x400, 0x3FF), (0x123, 0x103), (0x7C1, 0x7C0)])
def test_loses_arbitration_without_a_trace_and_sends_again(mine, rival):
    """The winner's frame must arrive whole: the Player lets go in the bit it loses. It reports the loss,
    throws the rest of the frame away, and sends it when the host asks again."""
    b, e = bus()
    r, node = b.add(Rival("can", rival, [1, 2, 3])), b.add(CanRx("can", BIT, tol=3))
    e.send(host_bytes(mine, [9, 8, 7, 6]))
    b.run_until(lambda: e.out(), 200 * BIT)
    lost_at = e.received[0][0] - r.t0
    differ = next(i for i, (x, y) in enumerate(zip(can_stuff(body(mine, [9] * 4)), can_stuff(body(rival, [1] * 3)))) if x != y)
    assert differ * BIT < lost_at < (differ + 1) * BIT
    e.send(host_bytes(mine, [9, 8, 7, 6]))
    finish(b, e, 2)
    assert e.out() == [LOST, OK] and node.errors == [] and r.won
    assert node.frames == [(rival, [1, 2, 3]), (mine, [9, 8, 7, 6])]


@pytest.mark.parametrize("mine, rival", [(0x100, 0x080), (0x080, 0x100)])
def test_whoever_starts_first_one_frame_arrives(mine, rival):
    """Both wait for the same busy bus. The rival starts anywhere from the beginning of the third bit of
    intermission to after our own start bit. The higher priority must arrive whole, then the other one.
    (An earlier version prepared its frame after the bus was free, blind for 46 cycles: a rival that
    started in them was destroyed, and so was our frame. Review of 17 December.)"""
    for at in range(-BIT, 26, 5):
        b, e = bus()
        other = b.add(CanTx("can", BIT, start=2500))
        other.send(0x7F0, [0x55])
        node = b.add(CanRx("can", BIT, tol=BIT / 4))
        e.send(host_bytes(mine, [0xC3]))
        b.run_until(lambda: other.acks, 200 * BIT)
        w = b.wave("can")
        b.run(BIT)
        ack_end = max(c for c in range(len(w)) if w[c] == 0) + 1
        r = b.add(Rival("can", rival, [0x3C], start=ack_end + 11 * BIT + at))
        b.run_until(lambda: e.out() and r.won is not None, 300 * BIT)
        b.run(12 * BIT)
        if at < 5 - BIT and e.out() == [OK]:  # on the edge of the third bit: their frame is under way, ours follows
            assert node.errors == [] and [i for i, _ in node.frames] == [0x7F0, rival, mine], (at, node.frames)
            continue
        first = min(mine, rival)
        assert node.errors == [] and [i for i, _ in node.frames] == [0x7F0, first], (at, node.errors, node.frames)
        assert e.out() == [OK if first == mine else LOST] and r.won == (first == rival), (at, e.out(), r.won)


# Identifier 0x4BF without data: stuff bits of both values before and in the CRC, and one after its last bit
HARD = (0x4BF, [])


def stuffed(ident, data):
    bits = body(ident, data)
    return can_stuff(bits + msb(can_crc15(bits), 15))


def test_notices_a_lost_bit_anywhere():
    """Somebody pulls the bus dominant during one recessive bit, for each of them in turn, stuff bits,
    CRC and CRC delimiter included: the Player must let go in that bit, and the next frame must be whole."""
    sent = stuffed(*HARD) + [1]
    for k in (k for k, v in enumerate(sent) if v):
        b, e = bus()
        e.send(host_bytes(*HARD))
        b.run_until(lambda: b.wave("can")[-1] == 0, 60 * BIT)
        sof = len(b.wave("can")) - 1
        p = b.add(Puller("can", [(sof + k * BIT, sof + (k + 1) * BIT)]))
        b.run((k + 1) * BIT + 10)
        assert e.out() == [LOST], f"bit {k}"
        assert sof + k * BIT < e.received[0][0] < sof + (k + 1) * BIT
        p.spans = []
        node = b.add(CanRx("can", BIT, tol=GRID))
        e.send(host_bytes(*HARD))
        finish(b, e, 2)
        assert e.out() == [LOST, OK] and node.frames == [HARD] and node.errors == [], f"bit {k}"


@pytest.mark.parametrize("a, z, lost", [(0.0, 0.64, False), (0.64, 0.80, True), (0.76, 1.0, False)])
def test_the_sample_point_is_at_70_percent(a, z, lost):
    b, e = bus()
    e.send(host_bytes(0x555, []))
    b.run_until(lambda: b.wave("can")[-1] == 0, 60 * BIT)
    sof = len(b.wave("can")) - 1
    b.add(Puller("can", [(int(sof + (1 + a) * BIT), int(sof + (1 + z) * BIT))]))  # ID10, a 1
    finish(b, e, 1)
    assert e.out() == [LOST if lost else NOACK]


def test_a_transceiver_that_does_not_answer():
    """TXD and RXD on two pins, RXD stuck recessive: the start bit does not come back, nothing more is sent."""
    b = Bench()
    b.net("txd")
    b.net("rxd", pull=1)
    e = player(b, "can_tx.s", {"uio0": "txd", "uio1": "s", "ui0": "rxd"}, {"uio0": "pp", "uio1": "pp"}, {"RX": 8})
    b.run(2000)
    e.send(host_bytes(0x155, [1]))
    b.run(200 * BIT)
    assert e.out() == [LOST] and b.wave("txd").count(0) < BIT


def test_a_late_host_is_reported_and_the_next_frame_is_whole():
    b, e = bus()
    h = host_bytes(0x321, [1, 2, 3, 4, 5, 6])
    e.send(h[:6])
    b.run_until(lambda: e.out(), 200 * BIT)
    assert e.out() == [LATE]
    e.send(h[6:] + host_bytes(0x0F0, [5]))
    node = b.add(CanRx("can", BIT, tol=GRID))
    finish(b, e, 2)
    assert e.out() == [LATE, OK] and node.frames == [(0x0F0, [5])] and node.errors == []


def test_keeps_up_with_the_serial_host():
    """One byte every 20 us, the FIFO's 4 places, the longest frame without a stuff bit."""
    b, e = bus()
    e.host_every = 1200
    e.send(host_bytes(0x15A5A5A5, [0x5A] * 8, ext=True))
    b.run_until(lambda: e.out(), 300 * BIT)
    assert e.out() == [NOACK]  # (and not LATE)


def test_waits_for_a_busy_bus():
    b, e = bus()
    other, node = b.add(CanTx("can", BIT, start=2500)), b.add(CanRx("can", BIT, tol=GRID))
    other.send(0x111, [0x55] * 8)
    b.run(1000)
    e.send(host_bytes(0x222, [1]))
    finish(b, e, 1)
    assert node.errors == [] and [i for i, _ in node.frames] == [0x111, 0x222] and other.acks == [True]
    assert not violations(judged("can_500k", b.wave("can")))


# ---------------------------------------------------------------------------- controls: these must be caught

def faulty(tmp_path, change):
    src = (Path(__file__).resolve().parents[2] / "firmware" / "protocols" / "can_tx.s").read_text()
    new = change(src)
    assert new != src
    (tmp_path / "bad.s").write_text(new)
    return str(tmp_path / "bad.s")


def test_control_a_transmitter_that_forgets_to_stuff(tmp_path):
    bad = faulty(tmp_path, lambda s: s.replace("jc   stuff1", "nop"))
    b, e = bus(program=bad)
    node = b.add(CanRx("can", BIT, tol=GRID))
    e.send(host_bytes(0x000, [0, 0]))
    b.run(80 * BIT)
    assert any("stuff" in m for m in node.errors)
    assert violations(judged("can_500k", b.wave("can"))).get("dom_max")


def test_control_a_wrong_bit_rate():
    b, e = bus({"BIT": 100})
    for f in frames(62, 4):
        e.send(host_bytes(*f))
    finish(b, e, 4)
    assert violations(judged("can_500k", b.wave("can"))).get("dom_min")


class Puller(Device):
    """Holds the bus dominant in the given cycles."""

    def __init__(self, net, spans):
        super().__init__()
        self.net, self.spans = net, spans

    def drive(self, c):
        return {self.net: 0 if any(a <= c < z for a, z in self.spans) else None}


@pytest.mark.parametrize("spans, rule", [([(3000, 3000 + 6 * BIT)], "dom_max"),  # an error flag
                                         ([(3000, 3120), (3120 + 8 * BIT, 3240 + 8 * BIT)], "idle")])
def test_control_error_flag_and_short_interframe_space(spans, rule):
    b, _ = bus()
    b.add(Puller("can", spans))
    b.run(40 * BIT)
    assert list(violations(judged("can_500k", b.wave("can")))) == [rule]

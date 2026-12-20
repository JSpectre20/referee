# SPDX-License-Identifier: Apache-2.0
"""USB low-speed digital TX on two push-pull pads, 60 MHz."""

from functools import lru_cache
from itertools import groupby

import pytest

from protocol_bench import ROOT, Bench, capture, contract, have_sigrok, player, sigrok

J, K, SE0 = (0, 1), (1, 0), (0, 0)
BIT = 40


def bits(data):
    return [(x >> i) & 1 for x in data for i in range(8)]


def crc(stream, width, poly):
    mask = (1 << width) - 1
    state = mask
    for bit in stream:
        feedback = (state ^ bit) & 1
        state >>= 1
        if feedback:
            state ^= poly
    return state ^ mask


def token(addr, ep):
    field = addr | (ep << 7)
    check = crc(bits([field, field >> 8])[:11], 5, 0x14)
    return [0x69, field & 255, (field >> 8) | (check << 3)]


def data0(payload):
    check = crc(bits(payload), 16, 0xa001)
    return [0xc3, *payload, check & 255, check >> 8]


def stuffed(packet):
    stream, ones = [], 0
    for bit in bits([0x80, *packet]):
        stream.append(bit)
        ones = ones + 1 if bit else 0
        if ones == 6:
            stream.append(None)
            ones = 0
    return stream


def transmitter(equ=None):
    b = Bench()
    b.net("dp", pull=0)
    b.net("dm", pull=1)
    e = player(b, "usb_ls_tx.s", {"uio0": "dp", "uio1": "dm"},
               {"uio0": "pp", "uio1": "pp"}, equ)
    assert e.words <= 96
    e.host_every = 1200
    b.run(1200)  # let the outputs settle to J after the RUN check
    return b, e


def send(b, e, packet, length=None, status=0):
    start = b.cycle
    count = len(e.out())
    e.send(len(packet) if length is None else length, packet)
    b.run_until(lambda: len(e.out()) > count, 12000)
    assert e.out()[-1] == status
    b.run(100)
    return list(zip(b.wave("dp")[start:], b.wave("dm")[start:]))


def check_wire(w, packet):
    """Independent encoder. Compare every cycle, including the break before make."""
    first = w.index(SE0)
    assert first >= 4 * 1200 and w[:first] == [J] * first
    pos, state = first, J
    for bit in stuffed(packet):
        if bit == 1:
            expect = [state] * BIT
        else:  # zero or stuff zero
            state = K if state == J else J
            expect = [SE0] + [state] * (BIT - 1)
        assert w[pos:pos + BIT] == expect, (pos, bit)
        pos += BIT
    assert w[pos:pos + 80] == [SE0] * 80
    assert len(w) >= pos + 120 and w[pos + 80:] == [J] * (len(w) - pos - 80)
    return state


@lru_cache(None)
def program(name):
    return contract.Program(contract.Contract((ROOT / "contracts" / f"{name}.yaml").read_text()))


def judge(name, w):
    dp, dm = zip(*w)
    rows, lost = capture.judge(program(name), [dp] if name == "usb_ls" else [dp, dm])
    assert lost == 0
    return [(r, m, v) for r, m, v, _ in rows]


def check_judges(w, last):
    # Each completed run after the starting idle must have both answers.
    # The last D- low includes the final K if the packet ended in K.
    for pin, name, labels in [(0, "usb_ls", ("j", "k")), (1, "usb_ls_eop", ("dm_low", "dm_high"))]:
        runs = [(v, len(list(g))) for v, g in groupby(s[pin] for s in w)]
        expected = []
        for value, width in runs[1:-1]:
            for suffix in ("_min", "_max"):
                expected.append((labels[value] + suffix, width, "PASS"))
        if pin:
            end = "after_k" if last == K else "after_j"
            expected.extend([(end + "_min", 80, "PASS"), (end + "_max", 80, "PASS")])
        assert judge(name, w) == expected


def decoded(w, layer):
    dp, dm = zip(*w)
    decoder = "usb_signalling:dp=DP:dm=DM:signalling=low-speed"
    if layer == "usb_packet":
        decoder += ",usb_packet"
    lines = sigrok(decoder, layer, {"DP": dp, "DM": dm}, every=1)
    return [line.split(": ", 1)[1] for line in lines]


CASES = [
    ([0xd2], ["PID: ACK"]),
    ([0x5a], ["PID: NAK"]),
    (token(0, 0), ["PID: IN", "Address: 0", "Endpoint: 0"]),
    (token(1, 1), ["PID: IN", "Address: 1", "Endpoint: 1"]),
    (data0([]), ["PID: DATA0"]),
    (data0([0]), ["PID: DATA0", "Databyte: 00"]),
    (data0([0xff]), ["PID: DATA0", "Databyte: FF"]),
    (data0([0xf9]), ["PID: DATA0", "Databyte: F9"]),  # stuff immediately before EOP
]


@pytest.mark.parametrize("packet,fields", CASES)
def test_packet(packet, fields):
    w = send(*transmitter(), packet)
    check_judges(w, check_wire(w, packet))
    if have_sigrok():
        link = decoded(w, "usb_signalling")
        assert link[0] == "SOP" and link[-4:] == ["SE0", "SE0", "J", "EOP"]
        assert [x for x in link if x not in ("J", "K")][1:-3] == [
            "Stuff bit: 0" if bit is None else str(bit) for bit in stuffed(packet)]
        expected = ["SYNC: 00000001", *fields]
        if packet[0] == 0x69:
            expected.append(f"CRC5: 0x{packet[-1] >> 3:02X}")
        if packet[0] == 0xc3:
            expected.append(f"CRC16: 0x{packet[-1]:02X}{packet[-2]:02X}")
        assert decoded(w, "usb_packet")[:-1] == expected


def test_successive_packets_and_stuffing():
    b, e = transmitter()
    # Raw stress patterns also exercise the SYNC final one, a run across a
    # byte boundary and the longest supported packet with no transitions
    # in the input data. They need not have a valid PID or CRC.
    for packet in ([0xff] * 4, [0, 0xf0, 3], [0xff, 0], data0([0xfa]), [0xd2]):
        w = send(b, e, packet)
        check_judges(w, check_wire(w, packet))


def test_bad_length_and_short_input():
    b, e = transmitter()
    for n in (0, 5, 255):
        assert set(send(b, e, [], length=n, status=2)) == {J}
    w = send(b, e, [0xc3], length=4, status=1)
    check_wire(w, [0xc3])
    assert e.model.state == "halted"
    assert not e.host_in


def test_bad_firmware():
    w = send(*transmitter({"EOP": 65}), [0xd2])
    assert ("after_k_min", 65, "VIOL") in judge("usb_ls_eop", w)


def pulse(state, width):
    # One-clock break between J and K. The pulse under test is exactly
    # width cycles on its high pin and width + 2 on the opposite low pin.
    other = K if state == J else J
    return [other] * 200 + [SE0] + [state] * width + [SE0] + [other] * 200


def eop(state, width):
    # Begin in idle and send two transitions if needed to finish in J.
    w = [J] * 200 + [SE0] + [K] * 39
    if state == J:
        w += [SE0] + [J] * 39
    return w + [SE0] * width + [J] * 200


# First decisive violations in ticks on the sampled digital bus. Move a
# single clock towards the legal region and demand CAN'T TELL instead.
@pytest.mark.parametrize("rule,lo,hi", [
    ("k", 29, 296), ("j", 29, 296), ("dm_low", 29, 386), ("dm_high", 29, 296),
    ("after_k", 72, 94), ("after_j", 72, 94)])
@pytest.mark.parametrize("side", ["min", "max"])
def test_band(rule, lo, hi, side):
    edge, direction = (lo, 1) if side == "min" else (hi, -1)
    for ticks, verdict in [(edge, "VIOL"), (edge + direction, "CANT")]:
        name = "usb_ls_eop"
        if rule.startswith("after_"):
            w = eop(K if rule == "after_k" else J, ticks)
        elif rule in ("j", "k"):
            name = "usb_ls"
            w = pulse(K, ticks) if rule == "k" else pulse(J, ticks - 2)
        else:
            w = pulse(J, ticks) if rule == "dm_high" else pulse(K, ticks - 2)
        target = rule + "_" + side
        assert [(m, v) for r, m, v in judge(name, w) if r == target] == [(ticks, verdict)]

# SPDX-License-Identifier: Apache-2.0
"""MODBUS Serial Line V1.02 §2.5.1 and Application Protocol V1.1b3 §§6.3, 6.6."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402

BIT = 3125  # 19200 baud
CHAR = 11 * BIT


def crc(data):
    reg = 0xffff
    for b in data:
        reg ^= b
        for _ in range(8):
            reg = (reg >> 1) ^ (0xa001 if reg & 1 else 0)
    return reg.to_bytes(2, "little")


def host(data):
    return [v for i, b in enumerate(data) for v in (int(i == len(data)-1), b)]


def send(packets, equ=None):
    b = Bench()
    b.net("tx", pull=1)
    b.net("enable", pull=0)
    e = player(b, "modbus_tx.s", {"uio0": "tx", "uio1": "enable"}, {"uio0": "pp", "uio1": "pp"}, equ)
    e.host_every = 1200
    b.run(1200)
    for p in packets:
        e.send(host(p))
    b.run_until(lambda: len(e.received) == len(packets), sum((len(p)+9)*CHAR for p in packets))
    b.run(500)
    assert e.out() == [0] * len(packets) and not e.host_in and not e.model.fifo_in
    return b.wave("tx"), b.wave("enable")


def inspect(tx, enable, packets):
    """The same sender replays both directions. Locate each start from TX alone."""
    at = 0
    frames = []
    for p in packets:
        begin = tx.index(0, at)
        assert (begin-at)*2 >= 7*CHAR, "short t3.5"
        at = begin
        for value in p + crc(p):
            start = tx.index(0, at)
            assert (start-at)*2 <= 3*CHAR, "long t1.5"
            bits = [0] + [(value >> i) & 1 for i in range(8)] + [value.bit_count() & 1, 1]
            assert tx[start:start+CHAR] == [bit for bit in bits for _ in range(BIT)]
            at = start + CHAR
        assert all(enable[begin:at]) and not enable[at]
        frames.append(tx[begin-BIT:at+200])
    assert all(tx[at:]) and not any(enable[at:])
    return frames


def test_known_crc():
    assert crc(b"123456789") == b"\x37\x4b"
    assert crc(bytes.fromhex("010300000002")) == b"\xc4\x0b"


@pytest.mark.parametrize("request_hex,response_hex", [
    ("01 03 00 00 00 02", "01 03 04 00 2a ff 01"),
    ("11 06 00 01 00 03", "11 06 00 01 00 03"),
])
def test_request_response(request_hex, response_hex):
    packets = [bytes.fromhex(x) for x in (request_hex, response_hex)]
    tx, enable = send(packets)
    frames = inspect(tx, enable, packets)
    v = judged("modbus", tx)
    assert all(k["PASS"] and not k["VIOL"] and not k["CANT"] for k in v.values()), v
    if have_sigrok():
        for wave, line in zip(frames, ("tx", "rx")):
            decoder = f"uart:{line}=TX:baudrate=19200:parity=even,modbus"
            text = sigrok(decoder, "modbus", {"TX": wave}, every=25)
            assert any("CRC correct" in s for s in text), text
            assert any(f"Function {packets[0][1]}:" in s for s in text), text
            assert not any("error" in s.lower() for s in text)


@pytest.mark.parametrize("name", ["low_min", "high_min", "low_max"])
@pytest.mark.parametrize("delta", [-12, 0, 12])
def test_one_cell(name, delta):
    maximum = name == "low_max"
    high = name == "high_min"
    limit = BIT / (0.99 if maximum else 1.01)
    width = round(limit) + delta
    tx = [1]*120 + ([0]*BIT if high else []) + [int(high)]*width + [int(not high)]*200
    verdict = judged("modbus", tx)[name]
    legal = width <= limit if maximum else width >= limit
    want = "CANT" if not delta else "PASS" if legal else "VIOL"
    assert verdict[want] == 1 and sum(verdict[k] for k in ("PASS", "CANT", "VIOL")) == 1


@pytest.mark.parametrize("field,value,rule", [
    ("DATA", 3190, "low_max"), ("PARITY", 3050, "high_min"),
    ("STOP", 3000, "high_min"), ("GAP", 35, None),
])
def test_timing_controls(field, value, rule):
    # 0x55 has isolated lows and
    # a low parity bit, making the following stop visible. 0x81 ends high with even parity.
    packets = [bytes([0x55, 0x81])]
    tx, enable = send(packets, {field: value})
    if rule:
        assert judged("modbus", tx)[rule]["VIOL"] > 0
    else:
        with pytest.raises(AssertionError, match="short t3.5"):
            inspect(tx, enable, packets)

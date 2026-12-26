# SPDX-License-Identifier: Apache-2.0
"""LIN 2.2A master-published frames, sampled before the transceiver."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402

BIT = 3125


def prepare(ident, data, classic=False):
    """Host side of a schedule entry. P1 is complemented, CRC is not used."""
    assert 0 <= ident < 60 and 1 <= len(data) <= 8
    p0 = (ident & 0x17).bit_count() & 1
    p1 = 1 ^ ((ident & 0x3a).bit_count() & 1)
    pid = ident | p0 << 6 | p1 << 7
    acc = 0 if classic else pid
    for byte in data:
        acc += byte
        if acc >= 256:
            acc -= 255
    return [len(data), pid, *data, acc ^ 255]


def send(host, equ=None):
    b = Bench()
    b.net("tx", pull=1)
    b.net("tag", pull=0)
    e = player(b, "lin_master.s", {"uio0": "tx", "uio1": "tag"}, {"uio0": "pp", "uio1": "pp"}, equ)
    e.host_every = 1200
    b.run(1200)
    e.send(host)
    b.run_until(lambda: e.received, (40 + 11 * (len(host) + 1)) * BIT)
    return b.wave("tx"), b.wave("tag"), e


def inspect(tx, tag, host):
    start = tx.index(0)
    mark = tx.index(1, start)
    sync = tx.index(0, mark)
    assert mark - start >= 13 * BIT, "short BREAK"
    assert sync - mark >= BIT and tag[sync]
    assert sync + 20*BIT - start <= 1.4 * 34 * BIT
    for i, value in enumerate([0x55] + host[1:]):
        begin = sync + i * 10 * BIT
        bits = [0] + [(value >> j) & 1 for j in range(8)] + [1]
        assert tx[begin:begin+10*BIT] == [bit for bit in bits for _ in range(BIT)]
    end = sync + len(host)*10*BIT
    assert end <= len(tx) and all(tx[end:])
    assert len(tx) - sync - 20*BIT <= 1.4 * (host[0]+1) * 10 * BIT
    assert not any(tag[sync+100:])


@pytest.mark.parametrize("n", range(1, 9))
def test_frames(n):
    data = [0xff, 1, 0x55, 0, 0xff, 0x11, 0x33, 0x7e][:n]
    ident = n * 7
    classic = n % 2 == 1
    host = prepare(ident, data, classic)
    tx, tag, e = send(host)
    assert e.out() == [0] and not e.host_in and not e.model.fifo_in
    inspect(tx, tag, host)
    if n in (1, 8):
        t = judged("lin", tx, tag)
        assert all(v["PASS"] and not v["VIOL"] and not v["CANT"] for v in t.values()), t
        assert t["delimiter"]["PASS"] == 1
    if have_sigrok():
        # sigrok closes the response after two idle characters.
        dec = f"uart:rx=TX:baudrate=19200,lin:version={1 if classic else 2}"
        lines = sigrok(dec, "lin", {"TX": tx + [1]*(30*BIT)}, every=25)
        assert any(f"ID: {ident:02X} Parity:" in s and "(ok)" in s for s in lines)
        assert [int(s.split("0x")[1], 16) for s in lines if "Data: 0x" in s] == data
        assert any(f"Checksum: 0x{host[-1]:02X}" in s for s in lines)
        assert not any("invalid" in s.lower() or "error" in s.lower() for s in lines)


def test_host_values_and_failure():
    assert prepare(0x12, [1]) == [1, 0x92, 1, 0x6c]
    assert prepare(0x12, [1], True)[-1] == 0xfe
    for host in ([0], [9], [1, 0x92]):
        tx, tag, e = send(host)
        assert e.out() == [1] and e.model.state == "halted" and tx[-1] and not tag[-1]


@pytest.mark.parametrize("delta", [-12, 0, 12])
@pytest.mark.parametrize("rule", ["low_min", "high_min", "low_max", "sync_max", "delimiter"])
def test_width(rule, delta):
    maximum = rule.endswith("max")
    high = not rule.startswith("low")
    limit = BIT if rule == "delimiter" else BIT / (0.995 if maximum else 1.005)
    width = round(limit) + delta
    tx = [1]*120 + ([0]*BIT if high else []) + [int(high)]*width + [int(not high)]*200
    tag = [0]*(len(tx)-350) + [int(rule == "delimiter")]*350
    verdict = judged("lin", tx, tag)[rule]
    legal = width <= limit if maximum else width >= limit
    want = "CANT" if delta == 0 else "PASS" if legal else "VIOL"
    assert verdict[want] == 1 and sum(verdict[k] for k in ("PASS", "VIOL", "CANT")) == 1


@pytest.mark.parametrize("field,value,rule", [
    ("DELIM", 3020, "delimiter"), ("START", 3060, "low_min"), ("DATA", 3180, "sync_max"),
    ("BREAK", 12 * BIT, None),
])
def test_mutants(field, value, rule):
    host = prepare(0x12, [1])
    tx, tag, e = send(host, {field: value})
    assert e.out() == [0]
    if rule:
        assert judged("lin", tx, tag)[rule]["VIOL"] > 0
    else:
        with pytest.raises(AssertionError, match="short BREAK"):
            inspect(tx, tag, host)

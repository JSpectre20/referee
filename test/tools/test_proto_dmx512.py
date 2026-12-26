# SPDX-License-Identifier: Apache-2.0
"""ANSI E1.11-2024 Table 6, logic TX plus a separate phase qualifier."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402


def bus(data, equ=None, full=False):
    b = Bench()
    b.net("tx", pull=1)
    b.net("tag", pull=0)
    e = player(b, "dmx512_tx.s", {"uio0": "tx", "uio1": "tag"}, {"uio0": "pp", "uio1": "pp"}, equ)
    e.host_every = 1200
    b.run(1200)
    e.send([int(full)] + data)
    b.run_until(lambda: e.received, 24000 + 2900 * (len(data) + 1))
    b.run(1200)
    return b.wave("tx"), b.wave("tag"), e


def inspect(tx, tag, data):
    """Check every clock, including non-data intervals, without using the qualifier for alignment."""
    start = tx.index(0)
    rise = tx.index(1, start)
    slot = tx.index(0, rise)
    assert rise - start == 176 * 60 and slot - rise == 16 * 60
    assert tag[rise] == tag[slot] == 1
    for value in [0] + data:
        bits = [0] + [(value >> k) & 1 for k in range(8)] + [1, 1]
        want = [bit for bit in bits for _ in range(240)] + [1] * 60
        assert tx[slot:slot+len(want)] == want
        assert not any(tag[slot+100:slot+len(want)])
        slot += len(want)
    assert all(tx[slot:])
    assert 1204 * 60 <= slot - start < 60_000_000


@pytest.mark.parametrize("count", [24, 512])
def test_slots(count):
    data = [(i * 85) & 255 for i in range(count)]
    tx, tag, e = bus(data, full=count == 512)
    assert e.out() == [0] and not e.host_in and not e.model.fifo_in
    inspect(tx, tag, data)
    table = judged("dmx512", tx, tag)
    assert all(v["PASS"] and not v["VIOL"] and not v["CANT"] for v in table.values()), table
    assert table["break_min"]["PASS"] == table["mab_min"]["PASS"] == 1
    if have_sigrok():
        lines = sigrok("dmx512:dmx=TX", "dmx512", {"TX": tx})
        assert not any("Invalid" in s for s in lines)
        assert [int(s.split(" / ")[-1], 16) for s in lines if " / 0x" in s] == [0] + data


def test_missed_host_deadline():
    tx, _, e = bus([0xaa])
    assert e.out() == [1] and e.model.state == "halted" and all(tx[-1200:])


@pytest.mark.parametrize("name,limit", [
    ("break_min", 5520), ("mab_min", 720),
    ("low_min", 235.2), ("high_min", 235.2), ("low_max", 244.8),
])
@pytest.mark.parametrize("delta", [-8, 0, 8])
def test_rule_boundaries(name, limit, delta):
    high = name in ("mab_min", "high_min")
    width = round(limit) + delta
    tx = [1]*100 + ([0]*240 if high else []) + [int(high)]*width + [int(not high)]*150
    tagged = name in ("break_min", "mab_min")
    tag = [0]*(len(tx)-210) + [int(tagged)]*210
    v = judged("dmx512", tx, tag)[name]
    legal = width <= limit if name == "low_max" else width >= limit
    want = "CANT" if not delta else "PASS" if legal else "VIOL"
    assert v[want] == 1 and sum(v[k] for k in ("PASS", "CANT", "VIOL")) == 1


@pytest.mark.parametrize("field,value,name", [
    ("BREAK", "90us", "break_min"), ("MAB", "11us", "mab_min"),
    ("START", 222, "low_min"), ("DATA", 254, "low_max"),
])
def test_timing_mutants(field, value, name):
    tx, tag, e = bus([0x55]*24, {field: value})
    assert e.out() == [0]
    assert judged("dmx512", tx, tag)[name]["VIOL"] > 0

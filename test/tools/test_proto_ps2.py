# SPDX-License-Identifier: Apache-2.0
"""PS/2 device, both directions. Trace times are 60 MHz pad cycles."""

from collections import Counter
from functools import lru_cache

import pytest

from protocol_bench import ROOT, Bench, capture, contract, have_sigrok, player, sigrok
from bench import Device

US = 60


def frame(value):
    bits = [(value >> i) & 1 for i in range(8)]
    return [0, *bits, 1 ^ (sum(bits) % 2), 1]


def device(equ=None):
    b = Bench()
    b.net("clk", pull=1)
    b.net("data", pull=1)
    e = player(b, "ps2_device.s", {"uio0": "clk", "uio1": "data"},
               {"uio0": "od", "uio1": "od"}, equ)
    assert e.words <= 96
    e.host_every = 1200
    return b, e


@lru_cache(None)
def program(name):
    return contract.Program(contract.Contract((ROOT / "contracts" / f"{name}.yaml").read_text()))


def judge(clk, data=None):
    p = program("ps2_host" if data is None else "ps2")
    rows, lost = capture.judge(p, [clk] if data is None else [clk, data])
    assert lost == 0
    return [(r, t, v) for r, t, v, _ in rows]


def edges(w):
    return [i for i in range(1, len(w)) if w[i] != w[i - 1]]


def check_tx(clk, data, values):
    """Decode falling-edge samples and check the times directly on both wires."""
    transitions = edges(clk)
    assert len(transitions) == 22 * len(values)
    falls, rises = transitions[::2], transitions[1::2]
    changes = edges(data)
    expected_changes = []
    previous = 1
    for i, fall in enumerate(falls):
        start = i % 11 == 0
        assert rises[i] - fall == 33 * US
        if not start:
            assert fall - rises[i - 1] == 40 * US
        bit = frame(values[i // 11])[i % 11]
        assert data[fall] == bit
        if previous != bit:
            change = changes[len(expected_changes)]
            assert fall - change == 20 * US
            since_rise = change - (rises[i - 1] if i else 0)
            if start:
                assert since_rise >= 50 * US
            else:
                assert since_rise == 20 * US
            expected_changes.append(change)
        previous = bit
    assert changes == expected_changes
    assert clk[-1] == data[-1] == 1


def decoded(clk, data):
    lines = sigrok("ps2:clk=C:data=D", "ps2", {"C": clk, "D": data})
    return [s.split(": ", 1)[1] for s in lines]


def test_scan_codes():
    # The installed decoder emits an 11-bit word on the NEXT falling edge
    # and consumes that edge. Decode overlapping windows of real traffic.
    values = [0x15, 0xf0, 0x15, 0, 0xff, 0x55, 0x81]
    b, e = device()
    e.send(values)
    b.run_until(lambda: len(e.out()) == len(values), len(values) * 56000)
    assert e.out() == [0] * len(values)
    clk, data = b.wave("clk"), b.wave("data")
    check_tx(clk, data, values)
    if have_sigrok():
        falls = edges(clk)[::2]
        for i, value in enumerate(values[:-1]):
            window = slice(falls[i * 11] - 30 * US, falls[(i + 1) * 11] + 10 * US)
            annotations = decoded(clk[window], data[window])
            assert [s for s in annotations if s.startswith("Data: ")] == [f"Data: {value:02x}"]
            assert "Parity OK" in annotations and "Parity error" not in annotations

    rows = judge(clk, data)
    assert all(v == "PASS" for _, _, v in rows)
    changes = len(edges(data))
    n = len(values)
    assert Counter(r for r, _, _ in rows) == dict(
        low_min=11 * n, low_max=11 * n, high_min=10 * n, high_max=10 * n,
        setup_min=11 * n, setup_max=changes, hold_min=changes - n, idle_min=n - 1)


def test_bad_clock():
    b, e = device({"LOW": "25us"})
    e.send(0x15)
    b.run_until(lambda: e.out(), 55000)
    rows = judge(b.wave("clk"), b.wave("data"))
    assert [(r, t) for r, t, v in rows if v != "PASS"] == [("low_min", 1500)] * 11


class Host(Device):
    """Open-drain request, then change each bit 15 us into a device low.
    Record the actual rising-edge samples, including the link ACK."""

    def __init__(self, value, parity_error=False, stop_error=False):
        super().__init__()
        self.bits = frame(value)[1:]
        self.bits[8] ^= parity_error
        self.bits[9] ^= stop_error
        self.prev = 1
        self.data = 1
        self.falls = []
        self.samples = []

    def drive(self, c):
        if c == 115 * US:
            self.data = 0
        if self.falls and c == self.falls[-1] + 15 * US:
            i = len(self.falls) - 1
            self.data = self.bits[i] if i < 10 else 1
        return {"clk": 0 if 10 * US <= c < 130 * US else None,
                "data": None if self.data else 0}

    def sample(self, c, lv):
        if c > 130 * US:
            if self.prev and not lv["clk"]:
                self.falls.append(c)
            if not self.prev and lv["clk"]:
                self.samples.append(lv["data"])
        self.prev = lv["clk"]


@pytest.mark.parametrize("value", [0xed, 0xff])
def test_host_request_has_priority(value):
    b, e = device()
    host = b.add(Host(value))
    e.send(0x15)
    b.run_until(lambda: len(e.out()) == 3, 125000)
    assert e.out() == [1, value, 0]
    assert host.samples[:11] == frame(value)[1:] + [0]
    clk, data = b.wave("clk"), b.wave("data")
    times = edges(clk)
    assert times[:2] == [10 * US, 130 * US]
    assert edges(data)[0] - times[0] >= 100 * US and edges(data)[0] < times[1]
    assert times[2] - times[0] <= 15000 * US
    assert times[23] - times[2] <= 2000 * US
    assert all(times[i + 1] - times[i] == 33 * US for i in range(2, 23, 2))
    assert all(times[i + 1] - times[i] == 40 * US for i in range(3, 22, 2))
    ack = [t for t in edges(data) if times[21] < t < times[22]]
    assert len(ack) == 1 and data[ack[0]] == 0
    cut = times[23] + 10 * US
    assert data[cut] == 1
    rows = judge(clk[:cut])
    assert all(v == "PASS" for _, _, v in rows)
    assert Counter(r for r, _, _ in rows) == dict(
        low_min=12, low_max=11, inhibit=1, high_min=10, high_max=10)
    check_tx(clk[cut:], data[cut:], [0x15])


@pytest.mark.parametrize("error", [2, 3])
def test_no_ack_for_bad_parity_or_stop(error):
    b, e = device()
    h = b.add(Host(0xed, parity_error=error == 2, stop_error=error == 3))
    b.run(65000)
    assert e.out() == [error]
    assert len(h.falls) == 10 and h.samples == h.bits


class Inhibit(Device):
    def drive(self, c):
        return {"clk": 0 if 200 * US <= c < 330 * US else None}


def test_abort_and_replay():
    b, e = device()
    b.add(Inhibit())
    e.send(0x15)
    b.run(331 * US)
    assert e.out() == [4] and b.wave("data")[-1] == 1
    e.send(0x15)
    b.run_until(lambda: len(e.out()) == 2, 56000)
    assert e.out() == [4, 0]
    check_tx(b.wave("clk")[330 * US:], b.wave("data")[330 * US:], [0x15])


def test_host_abort():
    b, e = device()
    b.add(Host(0xff))
    b.add(Inhibit())
    b.run(326 * US)
    assert e.out() == [5]


# First violating tick relative to each reference limit on this sampled
# bus. One tick towards the limit must give an uncertain answer.
@pytest.mark.parametrize("rule,limit,offset", [
    ("low_min", 30, -8), ("low_max", 50, 29),
    ("high_min", 30, -3), ("high_max", 50, 41),
    ("setup_min", 5, -4), ("setup_max", 25, 41),
    ("hold_min", 5, -7), ("idle_min", 50, -3), ("inhibit", 100, -9)])
def test_band(rule, limit, offset):
    for delta, want in [(offset, "VIOL"), (offset + (1 if offset < 0 else -1), "CANT")]:
        t = limit * US + delta
        high, low = [1] * 300, [0] * 300
        if rule.startswith("setup"):
            clk = high + [1] * t + low
            data = high + [0] * t + low
        elif rule in ("hold_min", "idle_min"):
            clk = high + low + [1] * t + high
            data = high + high + [1] * t + low
        elif rule.startswith("high"):
            clk = high + low + [1] * t + low
            data = [1] * len(clk)
        else:
            clk = high + [0] * t + high
            data = [1] * len(clk)
        for wires in ([data, None] if rule.startswith(("low", "high")) else
                      [None] if rule == "inhibit" else [data]):
            rows = judge(clk, wires)
            assert [(m, v) for r, m, v in rows if r == rule] == [(t, want)]

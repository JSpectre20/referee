# SPDX-License-Identifier: Apache-2.0
"""AM2302 at 60 MHz. Independent peers for the sensor and reader roles."""

from functools import lru_cache

import pytest

from protocol_bench import ROOT, Bench, capture, contract, have_sigrok, player, sigrok
from bench import Device

US = 60


def packet(humidity, temperature):
    """Tenths, sign and magnitude, big endian, then the low byte of the sum."""
    t = abs(temperature) | (0x8000 if temperature < 0 else 0)
    data = [humidity >> 8, humidity & 255, t >> 8, t & 255]
    return data + [sum(data) & 255]


def device(peer=None, equ=None):
    b = Bench()
    b.net("dq", pull=1)
    if peer:
        b.add(peer)
    e = player(b, "dht22.s", {"uio0": "dq"}, {"uio0": "od"}, equ)
    assert e.words <= 96
    e.host_every = 1200
    return b, e


class Host(Device):
    """Initiate a reading, then sample DQ 45 us after each cell rise."""

    def __init__(self, start=50 * US, width=1000 * US):
        super().__init__()
        self.start, self.release = start, start + width
        self.prev, self.rises, self.sample_at = 1, 0, None
        self.bits = []

    def drive(self, c):
        return {"dq": 0 if self.start <= c < self.release else None}

    def sample(self, c, lv):
        if c > self.release and not self.prev and lv["dq"]:
            self.rises += 1
            if 2 <= self.rises <= 41:  # skip response and trailing release
                self.sample_at = c + 45 * US
        if c == self.sample_at:
            self.bits.append(lv["dq"])
        self.prev = lv["dq"]

    def read(self):
        assert len(self.bits) == 40
        return [sum(bit << (7 - k) for k, bit in enumerate(self.bits[i:i + 8]))
                for i in range(0, 40, 8)]


def edges(w):
    return [i for i in range(1, len(w)) if w[i] != w[i - 1]]


def decoded(w):
    lines = sigrok("am230x:sda=DQ:device=am230x/rht", "am230x", {"DQ": w})
    return [line.split(": ", 1)[1] for line in lines]


@lru_cache(None)
def program(name):
    return contract.Program(contract.Contract((ROOT / "contracts" / f"{name}.yaml").read_text()))


def judge(name, w):
    rows, lost = capture.judge(program(name), [w])
    assert lost == 0
    return [(r, t, v) for r, t, v, _ in rows]


class Sensor(Device):
    """Answer an observed start with independently scheduled open-drain lows."""

    def __init__(self, data, zero=26, one=70, delay=30):
        super().__init__()
        self.delay = delay
        self.highs = [one if byte & (128 >> k) else zero for byte in data for k in range(8)]
        self.fall = None
        self.start_width = None
        self.changes = {}
        self.level = None

    def drive(self, c):
        if c in self.changes:
            self.level = self.changes[c]
        return {"dq": self.level}

    def sample(self, c, lv):
        if self.start_width is not None:
            return
        if not lv["dq"] and self.fall is None:
            self.fall = c
        if lv["dq"] and self.fall is not None:
            self.start_width = c - self.fall
            assert 800 * US <= self.start_width <= 20000 * US
            at = c + self.delay * US
            self.changes[at] = 0
            self.changes[at + 80 * US] = None
            at += 160 * US
            for high in self.highs:
                self.changes[at] = 0
                self.changes[at + 50 * US] = None
                at += (50 + high) * US
            self.changes[at] = 0
            self.changes[at + 50 * US] = None


def check_trace(w, data):
    """The pin-level oracle knows just Table 7, the clock and the intended bytes."""
    a = edges(w)
    assert len(a) == 86 and w[0] == w[-1] == 1
    assert 800 * US <= a[1] - a[0] <= 20000 * US
    assert 10 * US <= a[2] - a[1] <= 200 * US
    for i in (2, 3):
        assert 75 * US <= a[i + 1] - a[i] <= 85 * US
    for i in range(40):
        fall, rise, end = a[4 + 2 * i:7 + 2 * i]
        assert 48 * US <= rise - fall <= 55 * US
        one = data[i // 8] & (128 >> (i % 8))
        lo, hi = (68, 75) if one else (22, 30)
        assert lo * US <= end - rise <= hi * US
    assert 45 * US <= a[85] - a[84] <= 55 * US


def check_judges(w):
    # Stateless contracts cannot identify the role of a pulse from a single
    # snapshot. Keep all edges and widths inside each capture window intact.
    a = edges(w)

    def window(first, last):
        return w[a[first] - 200:a[last] + 200]

    for i, role, cold in [(1, "go", "end"), (84, "end", "go")]:
        rows = judge("dht22_turnaround", window(i, i + 1))
        assert [(r, v) for r, _, v in rows[:2]] == [(cold + s, "CANT") for s in ("_min", "_max")]
        assert rows[2:] == [(role + s, a[i + 1] - a[i], "PASS") for s in ("_min", "_max")]

    assert judge("dht22_response", window(2, 4)) == [
        ("response_" + side + suffix, 80 * US, "PASS")
        for side in ("low", "high") for suffix in ("_min", "_max")]
    expected = []
    for i in range(4, 84, 2):
        low, high = a[i + 1] - a[i], a[i + 2] - a[i + 1]
        expected.extend([("low_min", low, "PASS"), ("low_max", low, "PASS"),
                         ("high_min", high, "PASS"),
                         ("zero_max" if high < 45 * US else "one_min", high, "PASS"),
                         ("high_max", high, "PASS")])
    assert judge("dht22", window(4, 84)) == expected


@pytest.mark.parametrize("humidity,temperature", [(0, 0), (658, -123), (1000, 800)])
def test_sensor(humidity, temperature):
    data = packet(humidity, temperature)
    host = Host()
    b, e = device(host)
    e.send(data)
    b.run_until(lambda: e.out(), 400000)
    b.run(300)
    w = b.wave("dq")
    assert e.out() == [0] and host.read() == data
    check_trace(w, data)
    if temperature < 0:
        check_judges(w)
    if have_sigrok():
        fields = decoded(w)
        assert [s for s in fields if s.startswith("Byte:")] == [f"Byte: 0x{x:02x}" for x in data]
        assert f"Humidity: {humidity / 10:.1f} %" in fields
        assert f"Temperature: {temperature / 10:.1f} °C" in fields
        assert fields[-2:] == ["Checksum: OK", "End"]


@pytest.mark.parametrize("zero,one,delay", [(30, 68, 10), (22, 75, 200)])
def test_reader_at_limits(zero, one, delay):
    data = packet(1000, -400)
    peer = Sensor(data, zero, one, delay)
    b, e = device(peer)
    e.send(0xff)
    b.run_until(lambda: len(e.out()) == 6, 400000)
    assert e.out() == data + [0]
    assert peer.start_width == 60001  # 30 x 2000 clocks plus the last LOOP
    check_trace(b.wave("dq"), data)


def test_reader_timeout():
    b, e = device()
    e.send(0xff)
    b.run(80000)
    assert e.out() == [1] and e.model.state == "halted"
    assert b.wave("dq")[-1] == 1


def test_short_start_and_underrun():
    b, e = device(Host(width=500 * US))
    e.send(0x02)
    b.run(50000)
    assert len(edges(b.wave("dq"))) == 2 and not e.out()
    b.add(Host(start=51000))
    b.run(130000)
    assert e.out() == [1] and e.model.state == "halted"
    assert b.wave("dq")[-1] == 1


def test_bad_firmware():
    b, e = device(Host(), {"ZERO": "16us"})
    e.send([0] * 5)
    b.run_until(lambda: e.out(), 300000)
    w = b.wave("dq")
    a = edges(w)
    rows = judge("dht22", w[a[4] - 200:a[84] + 200])
    assert [(r, t, v) for r, t, v in rows if v != "PASS"] == [("high_min", 960, "VIOL")] * 40


# Adjacent ticks on either side of the first decisive violation, measured
# from the Table 7 limit. Isolate one level and check its closing edge.
@pytest.mark.parametrize("name,rule,us,step", [
    ("dht22", "low_min", 48, -5), ("dht22", "low_max", 55, 14),
    ("dht22", "high_min", 22, -3), ("dht22", "zero_max", 30, 20),
    ("dht22", "one_min", 68, -3), ("dht22", "high_max", 75, 20),
    ("dht22_response", "response_low_min", 75, -5),
    ("dht22_response", "response_low_max", 85, 14),
    ("dht22_response", "response_high_min", 75, -3),
    ("dht22_response", "response_high_max", 85, 20),
    ("dht22_turnaround", "go_min", 10, -3), ("dht22_turnaround", "go_max", 200, 21),
    ("dht22_turnaround", "end_min", 45, -5), ("dht22_turnaround", "end_max", 55, 14)])
def test_band(name, rule, us, step):
    level = 0 if "low" in rule or rule.startswith("end") else 1
    for offset, want in [(step, "VIOL"), (step + (1 if step < 0 else -1), "CANT")]:
        width = us * US + offset
        pad = [1 - level] * 200
        rows = judge(name, pad + [level] * width + pad)
        assert [(m, v) for r, m, v in rows if r == rule] == [(width, want)]

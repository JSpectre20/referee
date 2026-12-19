# SPDX-License-Identifier: Apache-2.0
"""Standard-speed 1-Wire. Times below are pad cycles on an ideal 60 MHz bus."""

import pytest

from protocol_bench import ROOT, Bench, capture, contract, have_sigrok, player, sigrok
from bench import Device

US = 60
RESET, X = ord("S"), ord("X")


def bits(data):
    return [(byte >> i) & 1 for byte in data for i in range(8)]


class Target(Device):
    """Single drop. Sample writes at 30 us, answer the next slots with fixed data.
    Only the observed wire starts a timer. No access to the master's shift registers."""

    def __init__(self, write_bytes, reply, delay=30, width=120):
        self.nwrite, self.reply = 8 * write_bytes, bits(reply)
        self.delay, self.width = delay, width
        self.start = self.end = self.sample_at = -1
        self.prev, self.fall = 1, None
        self.written, self.slots = [], []

    def drive(self, c):
        return {"dq": 0 if self.start <= c < self.end else None}

    def sample(self, c, lv):
        level = lv["dq"]
        if self.prev and not level:
            self.fall = c
            if c >= self.end and self.end >= 0:
                i = len(self.slots) - self.nwrite
                self.slots.append(c)
                if i < 0:
                    self.sample_at = c + 30 * US
                elif i < len(self.reply) and not self.reply[i]:
                    self.start, self.end = c + 2 * US, c + 45 * US
        if not self.prev and level and c - self.fall >= 480 * US:
            self.start = c + self.delay * US
            self.end = self.start + self.width * US
            self.written.clear()
            self.slots.clear()
        if c == self.sample_at:
            self.written.append(level)
        self.prev = level


def master(target=None, equ=None):
    b = Bench()
    b.net("dq", pull=1)
    if target:
        b.add(target)
    e = player(b, "onewire_master.s", {"uio0": "dq"}, {"uio0": "od"}, equ)
    assert e.words <= 96
    e.host_every = 1200
    return b, e


def edges(w):
    return [i for i in range(1, len(w)) if w[i] != w[i - 1]]


def judge(w, presence=False):
    name = "onewire_presence" if presence else "onewire"
    p = contract.Program(contract.Contract((ROOT / "contracts" / f"{name}.yaml").read_text()))
    rows, lost = capture.judge(p, [w])
    assert lost == 0
    if presence:
        # RUN during reset low: its starting fall was never seen. Check both
        # cold-start answers explicitly before examining the presence pulse.
        assert [(r, v) for r, _, v, _ in rows[:2]] == [("pulse_min", "CANT"), ("pulse_max", "CANT")]
        rows = rows[2:]
    return [(r, t, v) for r, t, v, _ in rows]


def decoded(w):
    return [s.split(": ", 1)[1] for s in sigrok("onewire_link:owr=DQ", "onewire_link", {"DQ": w})]


@pytest.fixture(scope="module")
def transaction():
    data, reply = [0x33], [0x81, 0x00, 0xff, 0xa5, 0x56, 0x12, 0x80, 0x01]
    d = Target(len(data), reply)
    b, e = master(d)
    e.send(RESET)
    for byte in data + [0xff] * len(reply):
        e.send(X, byte)
    b.run_until(lambda: len(e.out()) == 1 + len(data) + len(reply), 400000)
    assert e.out() == [1] + data + reply
    assert d.written == bits(data)
    return b.wave("dq"), data, reply


def test_read_rom(transaction):
    w, data, reply = transaction
    reset, release, presence, end, *slots = edges(w)
    assert release - reset == 500 * US
    assert slots[0] - release >= 480 * US
    assert presence - release == 30 * US and end - presence == 120 * US
    assert judge(w[release - 200:end + 200], presence=True) == [
        ("delay_min", 1800, "PASS"), ("delay_max", 1800, "PASS"),
        ("pulse_min", 7200, "PASS"), ("pulse_max", 7200, "PASS")]
    falls, rises = slots[::2], slots[1::2]
    assert len(falls) == len(rises) == 8 * (len(data) + len(reply))
    for i, (a, z) in enumerate(zip(falls, rises)):
        if i:
            assert a - rises[i - 1] >= US
            assert 60 * US <= a - falls[i - 1] <= 120 * US
        if i < 8 * len(data):
            assert z - a == (6 if bits(data)[i] else 65) * US
        else:
            assert z - a == (6 if bits(reply)[i - 8 * len(data)] else 45) * US


@pytest.mark.skipif(not have_sigrok(), reason="sigrok-cli missing")
def test_decoder(transaction):
    w, data, reply = transaction
    assert decoded(w) == ["Reset", "Presence: true"] + [f"Bit: {x}" for x in bits(data + reply)]


def test_reset_beyond_range():
    # A diagnostic reset-only rule can reject some short resets but can
    # never certify a compliant one at 60 MHz. Keep it out of slot counts.
    p = contract.Program(contract.Contract("""
name: Reset probe
source: DS18B20 Rev 6 tRSTL
bus: {ppm: 100, skew: 5ns, vil: 0.242, vih: 0.606}
lines:
  DQ: {rise: scope 200ns, fall: scope 20ns}
rules:
  reset: {from: DQ fall, to: DQ rise, min: 480us}
"""))
    assert not p.cert["rules"][0]["can_pass"]
    for width, want in [(200, "VIOL"), (500, "CANT")]:
        rows, lost = capture.judge(p, [[1] * 200 + [0] * (width * US) + [1] * 200])
        assert lost == 0 and [v for _, _, v, _ in rows] == [want]


def test_write_train():
    data = [0xcc, 0, 0xff, 0x55, 0x81]
    b, e = master()
    e.send(RESET)
    for byte in data:
        e.send(X, byte)
    b.run_until(lambda: len(e.out()) == len(data) + 1, 250000)
    assert e.out() == [0] + data
    w = b.wave("dq")
    if have_sigrok():
        assert decoded(w) == ["Reset", "Presence: false"] + [f"Bit: {x}" for x in bits(data)]
    _, _, *slots = edges(w)
    assert len(slots) == 16 * len(data)
    expected = []
    for i, bit in enumerate(bits(data)):
        a, z = slots[2 * i:2 * i + 2]
        if i:
            assert 60 * US <= a - slots[2 * i - 2] <= 120 * US
            gap = a - slots[2 * i - 1]
            assert gap >= US
            expected.append(("recovery", gap, "PASS"))
        lo, hi = (1, 15) if bit else (60, 120)
        assert lo * US <= z - a <= hi * US
        for rule in ("low_min", "one_max" if bit else "zero_min", "low_max"):
            expected.append((rule, z - a, "PASS"))
    assert judge(w[slots[0] - 200:]) == expected


@pytest.mark.parametrize("delay,width,result", [(15, 60, 1), (60, 240, 1), (30, 600, 2)])
def test_presence_extremes(delay, width, result):
    b, e = master(Target(0, [], delay, width))
    e.send(RESET)
    b.run_until(lambda: e.out(), 65000)
    assert e.out() == [result]


def test_sample_point():
    class Sweep(Target):
        def sample(self, c, lv):
            super().sample(c, lv)
            if self.slots and self.slots[-1] == c:
                # Release on ticks 896 through 903 in successive read slots.
                self.end = c + 895 + len(self.slots)

    b, e = master(Sweep(0, [0]))
    e.send(RESET, X, 0xff)
    b.run_until(lambda: len(e.out()) == 2, 100000)
    assert e.out() == [1, 0x03]  # last high seen at release tick 897 (14.95 us)


@pytest.mark.parametrize("width", [25, 30, 35])
def test_no_blind_spot_between_write_widths(width):
    rows = judge([1] * 200 + [0] * (width * US) + [1] * 200)
    bad = {r for r, _, v in rows if v == "VIOL"}
    assert bad and bad <= {"one_max", "zero_min"}


def test_late_data_and_bad_zero():
    b, e = master(equ={"ZERO": "50us"})
    e.send(X)
    b.run(10000)
    assert all(b.wave("dq")) and not e.out()
    e.send(0)
    b.run_until(lambda: e.out(), 40000)
    bad = [(r, t, v) for r, t, v in judge(b.wave("dq")) if v != "PASS"]
    assert bad == [("zero_min", 3000, "VIOL")] * 8


# First violating tick on this bus, measured from the table limit. One tick
# closer must still be inside the band. The expected direction and time come
# directly from the table, independent of the compiler's threshold arithmetic.
@pytest.mark.parametrize("rule,limit,step", [
    ("low_min", 1, -5), ("one_max", 15, 13), ("zero_min", 60, -5),
    ("low_max", 120, 14), ("recovery", 1, -3), ("delay_min", 15, -3),
    ("delay_max", 60, 18), ("pulse_min", 60, -5), ("pulse_max", 240, 14)])
def test_band(rule, limit, step):
    for offset, answer in [(step, "VIOL"), (step - (1 if step > 0 else -1), "CANT")]:
        t = limit * US + offset
        presence = rule.startswith(("delay", "pulse"))
        if presence:
            high, low = (t, 7200) if rule.startswith("delay") else (1800, t)
            w = [0] * 200 + [1] * high + [0] * low + [1] * 200
        elif rule == "recovery":
            w = [1] * 200 + [0] * 360 + [1] * t + [0] * 360 + [1] * 200
        else:
            w = [1] * 200 + [0] * t + [1] * 200
        rows = judge(w, presence)
        assert [(r, m, v) for r, m, v in rows if v != "PASS"] == [(rule, t, answer)]

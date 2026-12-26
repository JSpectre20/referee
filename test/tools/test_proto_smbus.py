# SPDX-License-Identifier: Apache-2.0
"""SMBus 3.3.1 Write Byte and Read Byte with PEC (Figures 27 and 30).

The same I2C controller with slower deadlines. Sigrok decodes I2C framing,
the host and a one-register target independently compute the SMBus PEC.
"""

from functools import lru_cache

import pytest

from protocol_bench import ROOT, Bench, capture, contract, have_sigrok, player, sigrok
from bench import Device

SOURCE = ROOT / "firmware/engine/i2c_controller.s"
TIMING = dict(TLOW="5100ns", THIGH="4850ns", TSU="5100ns")  # 306 + 291 + 9 clocks
WRITE, READ, CMD = 0x58, 0x59, 0x10  # address 0x2c, command 0x10


def pec(data):
    """Host CRC-8, MSB first, including address bytes and direction bits."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) & 255) ^ (7 if crc & 128 else 0)
    return crc


def remainder(data):
    """Target polynomial division over whole bytes, including the check byte."""
    value = int.from_bytes(bytes(data), "big")
    while value >= 256:
        value ^= 0x107 << (value.bit_length() - 9)
    return value


class Target(Device):
    """One PEC-enabled register. Change the SDA drive only while SCL is low."""

    def __init__(self, corrupt=False):
        super().__init__()
        self.corrupt = corrupt
        self.value = None
        self.scl = self.sda = 1
        self.level = self.pending = None
        self.change = None
        self.active = False
        self.starts = self.stops = 0
        self.received, self.acks = [], []

    def drive(self, c):
        if c == self.change:
            self.level = self.pending
        return {"sda": self.level}

    def accept(self):
        if self.rx == [WRITE] or self.rx == [WRITE, CMD]:
            return True
        if self.rx == [WRITE, CMD, READ] and self.restart and self.value is not None:
            check = remainder(self.rx + [self.value, 0])
            self.reply = [self.value, check ^ int(self.corrupt)]
            return True
        if not self.restart and self.rx[:2] == [WRITE, CMD]:
            return len(self.rx) == 3 or (len(self.rx) == 4 and remainder(self.rx) == 0)
        return False

    def sample(self, c, lv):
        scl, sda = lv["scl"], lv["sda"]
        if scl and self.scl and sda != self.sda:
            if not sda:
                self.starts += 1
                self.restart = self.active
                if not self.active:
                    self.rx = []
                self.active = True
                self.bits, self.reply = [], []
                self.sending = False
            else:
                self.stops += 1
                self.received.append(self.rx)
                if not self.restart and len(self.rx) == 4 and self.accept():
                    self.value = self.rx[2]
                self.active = False
        elif self.active and scl and not self.scl:
            self.bits.append(sda)
        elif self.active and self.scl and not scl:
            n = len(self.bits)
            low = False
            if n == 8 and not self.sending:
                self.rx.append(sum(b << (7 - i) for i, b in enumerate(self.bits)))
                low = self.accept()
            elif n == 9:
                if self.sending:
                    self.acks.append(self.bits[-1])
                    self.reply.pop(0)
                self.sending = bool(self.reply)
                self.bits = []
            if self.sending and len(self.bits) < 8:
                low = not (self.reply[0] & (128 >> len(self.bits)))
            # Overlap a handoff of an existing low. Allow 0.6 us hold
            # before changing the wire or letting another driver take it.
            self.change = c + (1 if low and not sda else 36)
            self.pending = 0 if low else None
        self.scl, self.sda = scl, sda


def write(value, corrupt=False):
    payload = [WRITE, CMD, value]
    check = pec(payload) ^ int(corrupt)
    return b"S" + bytes_for_write(payload + [check]) + b"P"


def bytes_for_write(data):
    return b"".join(b"X" + bytes([n]) + b"A" for n in data)


def read():
    return b"S" + bytes_for_write([WRITE, CMD]) + b"S" + bytes_for_write([READ]) + b"X\xffKX\xffAP"


def transfer(stream, count, equ=None, corrupt=False):
    b = Bench()
    b.net("scl", pull=1)
    b.net("sda", pull=1)
    target = b.add(Target(corrupt))
    e = player(b, SOURCE, {"uio2": "scl", "uio3": "sda"}, {"uio2": "od", "uio3": "od"},
               {**TIMING, **(equ or {})})
    assert e.words <= 96
    e.host_every = 1200
    e.send(stream)
    b.run_until(lambda: len(e.out()) >= count, 180000)
    b.run(600)
    return b.wave("sda"), b.wave("scl"), e, target


def decoded(sda, scl):
    lines = sigrok("i2c:sda=SDA:scl=SCL", "i2c", {"SDA": sda, "SCL": scl})
    fields = [line.split(": ", 1)[1] for line in lines]
    return [s for s in fields if s not in ("0", "1", "Read", "Write")]


@lru_cache(None)
def program():
    return contract.Program(contract.Contract((ROOT / "contracts/smbus.yaml").read_text()), words=112)


def judge(sda, scl):
    rows, lost = capture.judge(program(), [sda, scl])
    assert lost == 0
    return [(r, t, v) for r, t, v, _ in rows]


def check_replies(out, value):
    # Each X returns the byte observed. Only bit 0 of A or K is current.
    assert len(out) == 20 and out[8] == out[19] == 0  # both STOPs completed
    assert out[:8:2] == [WRITE, CMD, value, pec([WRITE, CMD, value])]
    assert out[9:16:2] == [WRITE, CMD, READ, value]
    assert all(out[i] & 1 == 0 for i in (1, 3, 5, 7, 10, 12, 14, 16))
    assert out[18] & 1 == 1  # controller NACKs the final read byte
    assert out[17] == pec([WRITE, CMD, READ, out[15]]), "read PEC"


def check_decode(sda, scl, value):
    assert decoded(sda, scl) == [
        "Start", "Address write: 2C", "ACK", "Data write: 10", "ACK",
        f"Data write: {value:02X}", "ACK", f"Data write: {pec([WRITE, CMD, value]):02X}", "ACK", "Stop",
        "Start", "Address write: 2C", "ACK", "Data write: 10", "ACK",
        "Start repeat", "Address read: 2C", "ACK", f"Data read: {value:02X}", "ACK",
        f"Data read: {pec([WRITE, CMD, READ, value]):02X}", "NACK", "Stop"]


def check_wire(sda, scl):
    """Table 2 on ideal digital pins, including periods and edges skipped by the chip."""
    assert sda[0] == scl[0] == sda[-1] == scl[-1] == 1
    clock = [i for i in range(1, len(scl)) if scl[i] != scl[i - 1]]
    data = [i for i in range(1, len(sda)) if sda[i] != sda[i - 1]]
    falls, rises = clock[::2], clock[1::2]
    assert len(falls) == len(rises) == 84  # 9 bytes x 9 clocks, 2 STOPs and one restart
    periods = [b - a for a, b in zip(rises, rises[1:])]
    assert min(periods) == 606 and max(periods) <= 6000  # 10..100 kHz on this trace
    for fall, rise in zip(falls, rises):
        assert rise - fall >= 282
        assert rise - max(x for x in data if x < rise) >= 15
    assert not set(clock) & set(data)
    marks = [i for i in data if scl[i]]
    assert [sda[i] for i in marks] == [0, 1, 0, 0, 1]
    assert marks[2] - marks[1] >= 282  # bus free
    for start in (marks[0], marks[2], marks[3]):
        assert min(x for x in falls if x > start) - start >= 240
    for i in (1, 3, 4):
        assert marks[i] - max(x for x in rises if x < marks[i]) >= (282 if i == 3 else 240)
    highs = [b - a for a, b in zip(rises, falls[1:]) if not any(a < m < b for m in marks)]
    assert len(highs) == 81 and all(240 <= h <= 3000 for h in highs)


@pytest.mark.parametrize("value,wpec,rpec", [(0x00, 0x22, 0x5f), (0xa5, 0x50, 0x2d), (0xff, 0xd1, 0xac)])
def test_write_then_read(value, wpec, rpec):
    sda, scl, e, target = transfer(write(value) + read(), 20)
    check_replies(e.out(), value)
    assert (e.out()[6], e.out()[17]) == (wpec, rpec)
    assert target.value == value and (target.starts, target.stops) == (3, 2)
    assert target.received == [[WRITE, CMD, value, wpec], [WRITE, CMD, READ]]
    assert target.acks == [0, 1]
    check_wire(sda, scl)
    if have_sigrok():
        check_decode(sda, scl, value)
    rows = judge(sda, scl)
    assert all(v == "PASS" for _, _, v in rows)
    # Near-coincident SDA changes suppress some cross-line checks.
    highs, holds = {0x00: (60, 6), 0xa5: (54, 18), 0xff: (60, 16)}[value]
    counts = {name: sum(r == name for r, _, _ in rows) for name in program().idx}
    assert counts == dict(tLOW=84, tHIGH=highs, tHIGHmax=highs, tSUDAT=84,
                          tHDDAT=holds, tSUSTA=1, tHDSTA=3, tSUSTO=2, tBUF=1)


def test_bad_write_pec_is_nacked():
    sda, scl, e, target = transfer(write(0xa5, corrupt=True), 9)
    assert target.value is None and target.stops == 1
    assert [v & 1 for v in e.out()[1:8:2]] == [0, 0, 0, 1]
    assert e.out()[-1] == 0
    if have_sigrok():
        assert decoded(sda, scl)[-3:] == ["Data write: 51", "NACK", "Stop"]


def test_bad_read_pec_is_caught_by_host():
    sda, scl, e, _ = transfer(write(0xa5) + read(), 20, corrupt=True)
    with pytest.raises(AssertionError, match="read PEC"):
        check_replies(e.out(), 0xa5)
    rows = judge(sda, scl)
    assert rows and all(v == "PASS" for _, _, v in rows)


@pytest.mark.parametrize("equ,rule", [
    ({"TLOW": "4200ns"}, "tLOW"), ({"THIGH": "3600ns"}, "tHIGH"),
    ({"THIGH": "51us"}, "tHIGHmax"), ({"TSU": "3500ns"}, "tHDSTA")])
def test_bad_controller(equ, rule):
    sda, scl, e, target = transfer(write(0xa5), 9, equ)
    assert e.out()[-1] == 0 and target.value == 0xa5
    assert any(r == rule and v == "VIOL" for r, _, v in judge(sda, scl))


def interval(rule, width):
    # Each string is SDA,SCL. First transition establishes the history
    # needed by the guard. The last two delimit the interval under test.
    history, before, during, after = {
        "tLOW":     ("11", "11", "10", "11"),
        "tHIGH":    ("00", "10", "11", "10"),
        "tHIGHmax": ("00", "10", "11", "10"),
        "tSUDAT":   ("10", "10", "00", "01"),
        "tHDDAT":   ("10", "11", "10", "00"),
        "tSUSTA":   ("00", "10", "11", "01"),
        "tHDSTA":   ("10", "11", "01", "00"),
        "tSUSTO":   ("00", "00", "01", "11"),
        "tBUF":     ("00", "01", "11", "01"),
    }[rule]
    return [[int(history[i])] * 300 + [int(before[i])] * 400 +
            [int(during[i])] * width + [int(after[i])] * 400 for i in range(2)]


@pytest.mark.parametrize("rule,limit", [
    ("tLOW", 282), ("tHIGH", 240), ("tHIGHmax", 3000), ("tSUDAT", 15),
    ("tSUSTA", 282), ("tHDSTA", 240), ("tSUSTO", 240), ("tBUF", 282)])
def test_band(rule, limit):
    # In 60 MHz clocks, adjacent samples across each decisive boundary.
    offsets = (7, 6) if rule == "tHIGHmax" else (-3, -2)
    for step, want in zip(offsets, ["VIOL", "CANT"]):
        width = limit + step
        rows = judge(*interval(rule, width))
        assert [(m, v) for r, m, v in rows if r == rule] == [(width, want)]


@pytest.mark.parametrize("width,expected", [(2, []), (5, ["CANT"]), (6, ["PASS"])])
def test_hold_order(width, expected):
    # Note 2: no positive minimum. Too close to order can suppress a
    # verdict entirely. An early edge while SCL is high is outside this rule.
    rows = judge(*interval("tHDDAT", width))
    assert [v for r, _, v in rows if r == "tHDDAT"] == expected


def test_stale_low_only_proves_the_minimum():
    # No new rising edge, no tLOW verdict. A stale timestamp gives only
    # the hardware lower bound and cannot prove a 25 ms timeout.
    sda, scl = interval("tLOW", 18000)
    assert not any(r == "tLOW" for r, _, _ in judge(sda[:-400], scl[:-400]))
    assert [(m, v) for r, m, v in judge(sda, scl) if r == "tLOW"] == [(8192, "PASS")]

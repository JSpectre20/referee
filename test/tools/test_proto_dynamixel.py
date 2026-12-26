# SPDX-License-Identifier: Apache-2.0
"""DYNAMIXEL Protocol 2.0 on the Player bench: the Player is the controller (TX, direction, RX of the reply) and a
servo model answers a PING. Sources: the ROBOTIS e-Manual's Protocol 2.0 page (packet, stuffing, CRC field, the
1.5 ms byte-to-byte limit, the PING examples) and its XL430-W250 page (57,600 bit/s default, "Less than 3% of the
baud rate error margin will not affect to UART communication", Return Delay Time in units of 2 us).

The servo model and the decoder below are written here from those pages; they share no code with the firmware.
CRC-16 is checked against the four published PING packets (no decoder involved)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol_bench import Bench, have_sigrok, judged, player, sigrok  # noqa: E402
from bench import Device  # noqa: E402

BIT = 1042            # the Player's bit, 60 MHz / 57,600 = 1041.7
RDT_US = 100          # the fixture's Return Delay Time: register 9 = 50 (2 us units)
QUIET = 6 * 938 * 16  # the Player's end of reply: 1.5 ms without a start bit
SETTLED = 2000        # the Player has started and set its pins by then


def crc16(data):
    """CRC-16 of Protocol 2.0: polynomial 0x8005, initial 0, not reflected, no final XOR."""
    c = 0
    for b in data:
        c ^= b << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x8005) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
    return c


def stuff(body):
    """After every FF FF FD inside the packet (not the header), insert FD."""
    out = []
    for b in body:
        out.append(b)
        if out[-3:] == [0xFF, 0xFF, 0xFD]:
            out.append(0xFD)
    return out


def packet(ident, inst, params=(), error=None):
    """Instruction (error None) or status packet, stuffed, with its CRC low byte first."""
    body = stuff([inst] + ([] if error is None else [error]) + list(params))
    n = len(body) + 2  # length: instruction (+ error), parameters, CRC
    raw = [0xFF, 0xFF, 0xFD, 0x00, ident, n & 0xFF, n >> 8] + body
    c = crc16(raw)
    return raw + [c & 0xFF, c >> 8]


def unpack(data):
    """-> (id, instruction, error or None, params) from one packet, checking header, length, CRC and stuffing."""
    assert data[:4] == [0xFF, 0xFF, 0xFD, 0x00], f"header {data[:4]}"
    n = data[5] | data[6] << 8
    assert len(data) == 7 + n, f"length {n} for {len(data)} bytes"
    assert crc16(data[:-2]) == data[-2] | data[-1] << 8, "CRC"
    body, k = [], 7
    while k < len(data) - 2:
        body.append(data[k])
        if body[-3:] == [0xFF, 0xFF, 0xFD]:
            assert data[k + 1] == 0xFD, "unstuffed header pattern"
            k += 1
        k += 1
    inst = body[0]
    return (data[4], inst, body[1], body[2:]) if inst == 0x55 else (data[4], inst, None, body[1:])


PING_1 = [0xFF, 0xFF, 0xFD, 0x00, 0x01, 0x03, 0x00, 0x01, 0x19, 0x4E]                 # Protocol 2.0, Ping example 1
STATUS_1 = [0xFF, 0xFF, 0xFD, 0x00, 0x01, 0x07, 0x00, 0x55, 0x00, 0x06, 0x04, 0x26, 0x65, 0x5D]  # ID 1, 1030, fw 0x26


def test_crc_and_packets_of_the_published_examples():
    assert crc16(b"123456789") == 0xFEE8  # the CRC-16/BUYPASS catalogue check value
    assert packet(1, 0x01) == PING_1
    assert packet(0xFE, 0x01)[-2:] == [0x31, 0x42]
    assert packet(1, 0x55, [0x06, 0x04, 0x26], error=0) == STATUS_1
    assert packet(2, 0x55, [0x06, 0x04, 0x26], error=0)[-2:] == [0x6F, 0x6D]
    assert stuff([0x01, 0xFF, 0xFF, 0xFD, 0x02]) == [0x01, 0xFF, 0xFF, 0xFD, 0xFD, 0x02]


class Buffer(Device):
    """The half-duplex direction buffer: DIR 1 drives the bus with TX, DIR 0 releases it (one cycle of delay)."""

    def __init__(self):
        super().__init__()
        self.tx, self.dir = 1, 0

    def sample(self, c, lv):
        self.tx, self.dir = lv["tx"], lv["dir"]

    def drive(self, c):
        return {"bus": self.tx if self.dir else None}


class Servo(Device):
    """A servo on the bus: receives 8N1 at its own bit, answers a PING to its ID (or 254) with a status packet
    `rdt` cycles after the last stop bit of the instruction. `bit` is its own bit time."""

    def __init__(self, ident=1, model=1030, fw=0x26, rdt=RDT_US * 60, bit=BIT, reply=None, low_stop=None):
        super().__init__()
        self.ident, self.model, self.fw, self.rdt, self.bit = ident, model, fw, rdt, bit
        self.reply, self.low_stop = reply, low_stop  # a status packet to send instead; a byte whose stop bit is low
        self.got, self.packets, self.sent = [], [], []
        self.level, self.start, self.last_end = 1, None, None
        self.tx_bits, self.tx_at = [], None

    def sample(self, c, lv):
        level = lv["bus"]
        if self.tx_at is not None:  # transmitting: its own bits on the bus
            self.level = level
            return
        if self.start is None and self.level == 1 and level == 0:
            self.start, self.n, self.byte = c, 0, 0
            if self.got and c - self.last_end > 90_000:
                self.err(c, "more than 1.5 ms between bytes: the packet is dropped")
                self.got = []
        if self.start is not None and c == self.start + self.bit // 2 + self.n * self.bit:  # each cell's middle
            if self.n == 0 and level:
                self.start = None  # a glitch, not a start bit
            elif 1 <= self.n <= 8:
                self.byte |= level << (self.n - 1)
            elif self.n == 9:
                if not level:
                    self.err(c, "stop bit low")
                self.got.append(self.byte)
                self.start, self.last_end = None, c + self.bit // 2
                self.parse(self.last_end)
            self.n += 1
        self.level = level

    def parse(self, end):
        g = self.got
        while g and g[:min(len(g), 4)] != [0xFF, 0xFF, 0xFD, 0x00][:min(len(g), 4)]:
            g.pop(0)
        if len(g) < 7 or len(g) < 7 + (g[5] | g[6] << 8):
            return
        try:
            ident, inst, _, params = unpack(g)
        except AssertionError as e:
            self.err(end, f"bad packet {bytes(g).hex()}: {e}")
            self.got = []
            return
        self.packets.append((ident, inst, params))
        self.got = []
        if inst == 0x01 and ident in (self.ident, 0xFE):
            out = self.reply or packet(self.ident, 0x55, [self.model & 0xFF, self.model >> 8, self.fw], error=0)
            self.sent = out
            self.tx_bits = [v for k, b in enumerate(out) for v in [0] + [b >> i & 1 for i in range(8)] + [int(k != self.low_stop)]]
            self.tx_at = end + self.rdt

    def drive(self, c):
        if self.tx_at is None or c < self.tx_at:
            return {}
        k = (c - self.tx_at) // self.bit
        if k >= len(self.tx_bits):
            self.tx_at, self.tx_bits = None, []
            return {"bus": None}
        return {"bus": self.tx_bits[k]}


def host(data):
    return [v for i, b in enumerate(data) for v in (int(i == len(data) - 1), b)]


def exchange(instruction, servo=None, equ=None, every=1200, outs=None, extra=0):
    b = Bench()
    b.net("tx", pull=1)
    b.net("dir", pull=0)
    b.net("bus", pull=1)
    e = player(b, "dynamixel.s", {"uio0": "tx", "uio1": "dir", "uio4": "bus"}, {"uio0": "pp", "uio1": "pp"}, equ)
    e.host_every = every
    b.add(Buffer())
    s = servo or Servo()
    b.add(s)
    b.run(2000)
    e.send(host(instruction))
    want = outs if outs is not None else None
    b.run_until(lambda: 1 in e.out()[::2] or 2 in e.out()[::2] or 3 in e.out()[::2],
                (len(instruction) + 20) * 10 * BIT + QUIET + 60_000 + extra)
    b.run(2000)
    if want is not None:
        assert e.out() == want
    return b, e, s


def uart(wave, bit, start=0, end=None):
    """-> [(cycle of the start edge, byte)]: 8N1, least significant first, sampled in each cell's middle."""
    end, out, c = end or len(wave), [], start
    while True:
        try:
            c = wave.index(0, c, end)
        except ValueError:
            return out
        bits = [wave[c + bit * k + bit // 2] for k in range(10)]
        assert bits[0] == 0 and bits[9] == 1, f"framing at {c}: {bits}"
        out.append((c, sum(v << i for i, v in enumerate(bits[1:9]))))
        c += bit * 9 + bit // 2  # in the stop bit: look for the next falling edge from there


def directions(b):
    """The bus split by DIR: (bytes the controller drove, bytes the servo drove), each read by uart()."""
    bus, dr = b.wave("bus"), b.wave("dir")
    mine = [(c, v) for c, v in uart(bus, BIT) if dr[c]]
    theirs = [(c, v) for c, v in uart(bus, BIT) if not dr[c]]
    return [v for _, v in mine], [v for _, v in theirs]


def test_literal_ping_bits_no_decoder():
    """The published PING (ID 1) as 8N1 cells on the bus while DIR is high, compared cell by cell."""
    b, e, s = exchange(PING_1)
    bus, dr = b.wave("bus"), b.wave("dir")
    begin = dr.index(1, SETTLED)  # (a push-pull pin is high for one clock at RUN: skip it)
    first = bus.index(0, begin)
    assert first - begin in range(BIT - 2, BIT + 3)  # one idle bit after DIR rises
    cells = [v for byte in PING_1 for v in [0] + [byte >> i & 1 for i in range(8)] + [1]]
    want = [v for v in cells for _ in range(BIT)]
    assert bus[first:first + len(want)] == want
    release = dr.index(0, first)
    # released at the end of the last stop bit (DIR with TX; the bus follows TX one cycle later through the buffer)
    assert release - (first + len(want)) in range(-1, 3)


def test_ping_exchange_matches_the_published_status():
    """A servo with the published example's model 1030 and firmware 0x26: the Player receives exactly the published
    status packet, in OUT as (0, byte) pairs, then 1 after 1.5 ms of quiet."""
    b, e, s = exchange(PING_1, outs=[v for x in STATUS_1 for v in (0, x)] + [1])
    assert s.errors == [] and s.packets == [(1, 0x01, [])] and s.sent == STATUS_1
    mine, theirs = directions(b)
    assert mine == PING_1 and theirs == STATUS_1
    assert unpack(theirs) == (1, 0x55, 0, [0x06, 0x04, 0x26])
    bus, dr = b.wave("bus"), b.wave("dir")
    table = judged("dynamixel", bus, dr)
    assert all(v["VIOL"] == 0 and v["PASS"] > 0 for v in table.values()), table
    assert table["reply"]["PASS"] == 1 and table["reply"]["CANT"] == 0, table  # one verdict: the reply's first start bit
    if have_sigrok():
        text = sigrok("uart:rx=BUS:baudrate=57600", "uart=rx-data", {"BUS": bus}, every=6)
        got = [int(t.split()[-1], 16) for t in text]
        assert got == PING_1 + STATUS_1, text


def test_xl430_ping_and_stuffed_reply():
    """An XL430-W250 (model 1060) whose reply needs stuffing would be odd; a status whose parameters hold FF FF FD
    is built here on purpose: the Player passes the stuffed bytes through and the decoder unstuffs them."""
    reply = packet(1, 0x55, [0xFF, 0xFF, 0xFD, 0x24], error=0)
    assert 0xFD in reply[10:] and len(reply) == 16
    b, e, s = exchange(PING_1, Servo(reply=reply), outs=[v for x in reply for v in (0, x)] + [1])
    assert unpack(directions(b)[1]) == (1, 0x55, 0, [0xFF, 0xFF, 0xFD, 0x24])
    b, e, s = exchange(packet(1, 0x01), Servo(model=1060, fw=0x2E))
    assert unpack(directions(b)[1]) == (1, 0x55, 0, [0x24, 0x04, 0x2E])


def test_no_servo_with_that_id_ends_with_quiet():
    b, e, s = exchange(packet(7, 0x01), outs=[1])
    assert s.packets == [(7, 0x01, [])] and s.sent == []


def test_a_late_host_byte_cuts_the_packet_after_its_stop_bit():
    b = Bench()
    for n, p in (("tx", 1), ("dir", 0), ("bus", 1)):
        b.net(n, pull=p)
    e = player(b, "dynamixel.s", {"uio0": "tx", "uio1": "dir", "uio4": "bus"}, {"uio0": "pp", "uio1": "pp"})
    e.host_every = 1200
    b.add(Buffer())
    b.run(2000)
    e.send(host(PING_1)[:8])  # four bytes, none marked last, then nothing
    b.run(8 * 10 * BIT)
    assert e.out() == [3]
    dr = b.wave("dir")
    assert dr[-1] == 0 and sum(1 for a, c in zip(dr[SETTLED:], dr[SETTLED + 1:]) if a != c) == 2
    sent = uart(b.wave("tx"), BIT, SETTLED)
    assert [v for _, v in sent] == PING_1[:4]
    stop = sent[-1][0] + 9 * BIT  # the last byte's stop bit begins
    release = dr.index(0, dr.index(1, SETTLED))
    assert release - stop in range(BIT - 1, BIT + 3)  # the whole stop bit, then DIR falls


@pytest.mark.parametrize("after_us,received", [(1400, True), (1600, False)])
def test_the_player_waits_1_5_ms_for_a_reply(after_us, received):
    """The Player ends a reply after 1.5 ms without a start bit (the e-Manual's 1.5 ms byte-to-byte limit), counted
    from the release: a reply that starts 1,400 us after the packet is received; one that starts after 1,600 us
    finds the Player already done (OUT 1 alone)."""
    status = [v for x in STATUS_1 for v in (0, x)] + [1]
    b, e, s = exchange(PING_1, Servo(rdt=after_us * 60), extra=150_000)
    b.run(25 * 10 * BIT)  # (the late servo's reply has come and gone)
    assert s.sent == STATUS_1
    assert e.out() == (status if received else [1])


def test_a_reply_byte_with_a_low_stop_bit_gives_2():
    """The servo's fifth byte has a low stop bit: the Player passes the four before it, then OUT 2."""
    b, e, s = exchange(PING_1, Servo(low_stop=4), outs=[v for x in STATUS_1[:4] for v in (0, x)] + [2])


@pytest.mark.parametrize("rule,low,high,want", [
    ("low_min", 980, 3000, "VIOL"), ("low_min", 1042, 3000, "PASS"),
    ("high_min", 3000, 980, "VIOL"), ("high_min", 3000, 1042, "PASS"),
    ("low_max", 1110, 3000, "VIOL"), ("low_max", 1042, 3000, "PASS"),
])
def test_one_level_near_each_limit(rule, low, high, want):
    # Oracle from the XL430 page: a bit within 3 % of 1 / 57,600 s = 17.36 us: 16.85 .. 17.88 us (1011 .. 1073 cycles)
    ok = {"low_min": low / 60e6 >= 1 / 57600 / 1.03, "high_min": high / 60e6 >= 1 / 57600 / 1.03,
          "low_max": low / 60e6 <= 1.03 / 57600}[rule]
    assert ok == (want == "PASS")
    bus = [1] * 3000 + [0] * low + [1] * high + [0] * 3000 + [1] * 3000
    counts = judged("dynamixel", bus, [0] * len(bus))[rule]
    assert counts[want] >= 1, counts
    assert counts["VIOL"] == (1 if want == "VIOL" else 0), counts


@pytest.mark.parametrize("equ,rule", [({"BIT": 1080}, "low_max"), ({"BIT": 1000}, "low_min")])
def test_timing_mutants(equ, rule):
    b, e, s = exchange(PING_1, Servo(bit=equ["BIT"]), equ)
    assert judged("dynamixel", b.wave("bus"), b.wave("dir"))[rule]["VIOL"] > 0


def test_a_servo_that_answers_too_soon_is_accused():
    """Register 9 = 50 promises 100 us; a servo answering after 40 us breaks it (and risks a collision)."""
    b, e, s = exchange(PING_1, Servo(rdt=40 * 60))
    reply = judged("dynamixel", b.wave("bus"), b.wave("dir"))["reply"]
    assert reply["VIOL"] == 1 and reply["PASS"] == 0, reply


def test_releasing_before_the_stop_bit_ends_is_accused():
    """A planted fault: DIR falls half-way through the last stop bit (the servo would see it end early)."""
    src = (Path(__file__).resolve().parents[2] / "firmware/protocols/dynamixel.s").read_text()
    assert "last:   waitd BIT " in src
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".s", delete=False) as f:
        f.write(src.replace("last:   waitd BIT ", "last:   waitd BIT/2 "))
    try:
        b = Bench()
        for n, p in (("tx", 1), ("dir", 0), ("bus", 1)):
            b.net(n, pull=p)
        e = player(b, f.name, {"uio0": "tx", "uio1": "dir", "uio4": "bus"}, {"uio0": "pp", "uio1": "pp"})
        e.host_every = 1200
        b.add(Buffer())
        b.run(2000)
        e.send(host(PING_1))
        b.run(14 * 10 * BIT)
        assert judged("dynamixel", b.wave("bus"), b.wave("dir"))["stop_kept"]["VIOL"] == 1
    finally:
        Path(f.name).unlink()


def test_most_significant_first_is_caught_by_the_servo_not_the_referee():
    """A planted fault: `sho TX, msb`. Every timing rule still passes; the servo model never finds a packet, never
    answers, and the Player ends with quiet."""
    src = (Path(__file__).resolve().parents[2] / "firmware/protocols/dynamixel.s").read_text()
    assert "sho  TX                 ; least significant first" in src
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".s", delete=False) as f:
        f.write(src.replace("sho  TX                 ; least significant first", "sho  TX, msb"))
    try:
        b = Bench()
        for n, p in (("tx", 1), ("dir", 0), ("bus", 1)):
            b.net(n, pull=p)
        e = player(b, f.name, {"uio0": "tx", "uio1": "dir", "uio4": "bus"}, {"uio0": "pp", "uio1": "pp"})
        e.host_every = 1200
        b.add(Buffer())
        s = Servo()
        b.add(s)
        b.run(2000)
        e.send(host(PING_1))
        b.run_until(lambda: e.out() != [], 14 * 10 * BIT + QUIET + 20_000)
        assert e.out() == [1] and s.packets == [] and s.sent == []
        assert directions(b)[0] != PING_1  # (shifting left sends SRO's high byte, the host flag, not the data)
        assert all(v["VIOL"] == 0 for v in judged("dynamixel", b.wave("bus"), b.wave("dir")).values())
    finally:
        Path(f.name).unlink()


def late_release(delay):
    """A controller that releases the bus `delay` cycles after the stop bit ends (the firmware with a longer wait)."""
    src = (Path(__file__).resolve().parents[2] / "firmware/protocols/dynamixel.s").read_text()
    assert "last:   waitd BIT " in src
    import tempfile
    f = tempfile.NamedTemporaryFile("w", suffix=".s", delete=False)
    f.write(src.replace("last:   waitd BIT ", f"last:   waitd BIT+{delay} "))
    f.close()
    return f.name


@pytest.mark.parametrize("late_us", [20, 30, 60])
def test_a_late_release_never_blames_the_servo(late_us):
    """The servo counts its 100 us from the packet's end, not from DIR's fall, and no source bounds how late a
    controller may let go: after a late release `reply` gives no answer (it judged a false VIOLATION before)."""
    name = late_release(late_us * 60)
    try:
        b = Bench()
        for n, pl in (("tx", 1), ("dir", 0), ("bus", 1)):
            b.net(n, pull=pl)
        e = player(b, name, {"uio0": "tx", "uio1": "dir", "uio4": "bus"}, {"uio0": "pp", "uio1": "pp"})
        e.host_every = 1200
        b.add(Buffer())
        s = Servo()
        b.add(s)
        b.run(SETTLED)
        e.send(host(PING_1))
        b.run_until(lambda: 1 in e.out()[::2], 25 * 10 * BIT + QUIET + 60_000)
        assert s.sent == STATUS_1 and e.out() == [v for x in STATUS_1 for v in (0, x)] + [1]
        reply = judged("dynamixel", b.wave("bus"), b.wave("dir"))["reply"]
        assert reply["VIOL"] == 0 and reply["PASS"] == 0, reply
    finally:
        Path(name).unlink()



class MidServo(Servo):
    """A servo that counts its Return Delay Time from the middle of the last stop bit, where it samples it: the
    earliest origin a servo can have (no valid stop sample comes before the stop bit's rise)."""

    def parse(self, end):
        super().parse(end - self.bit // 2)


RULE_BEFORE = "reply:     {from: DIR fall, to: BUS fall, min: RDT - BIT, when:"  # until 25 December: a false VIOLATION
RULE_RDT = "reply:     {from: BUS rise, to: BUS fall, min: RDT, when:"  # no room for a delay timer 3 % fast
RULE_NOW = "reply:     {from: BUS rise, to: BUS fall, min: RDT*97/100, when:"


def reply_judged(bus, dr, rule=RULE_NOW):
    """`reply` on these waves, under the contract's rule or under `rule` in its place (a negative control)."""
    import protocol_bench as pb
    text = (Path(__file__).resolve().parents[2] / "contracts/dynamixel.yaml").read_text()
    assert RULE_NOW in text
    prog = pb.contract.Program(pb.contract.Contract(text.replace(RULE_NOW, rule)))
    verdicts, lost = pb.capture.judge(prog, [[w[0]] * 40 + [v or 0 for v in w] + [w[-1]] * 400 for w in (bus, dr)])
    assert lost == 0
    return pb.capture.table(prog, verdicts)["reply"]


def reply_exchange(servo, release=0, player_bit=None):
    """The published PING with the Player releasing DIR `release` cycles after its last stop bit ends and its bit set
    to `player_bit` cycles; the exchange must come out right (status received, no servo error). -> (bus, DIR)"""
    name = late_release(release) if release else "dynamixel.s"
    try:
        b = Bench()
        for n, pl in (("tx", 1), ("dir", 0), ("bus", 1)):
            b.net(n, pull=pl)
        e = player(b, name, {"uio0": "tx", "uio1": "dir", "uio4": "bus"}, {"uio0": "pp", "uio1": "pp"},
                   {"BIT": player_bit} if player_bit else None)
        e.host_every = 1200
        b.add(Buffer())
        b.add(servo)
        b.run(SETTLED)
        e.send(host(PING_1))
        b.run_until(lambda: 1 in e.out()[::2], 25 * 10 * BIT + QUIET + 60_000)
        assert servo.errors == [] and servo.sent == STATUS_1, (servo.errors, servo.sent)
        assert e.out() == [v for x in STATUS_1 for v in (0, x)] + [1]
        return b.wave("bus"), b.wave("dir")
    finally:
        if release:
            Path(name).unlink()


def stop_rise_to_reply(bus, dr):
    """Cycles from the rise into the last stop bit (the last rise before DIR falls) to the reply's first fall."""
    fall = next(i for i in range(SETTLED, len(dr)) if dr[i - 1] == 1 and dr[i] == 0)
    rise = max(i for i in range(1, fall) if bus[i - 1] == 0 and bus[i] == 1)
    return next(i for i in range(fall, len(bus)) if bus[i - 1] and not bus[i]) - rise


def test_a_legal_servo_after_a_slightly_late_release_is_not_accused():
    """(a) The Player lets go 420 cycles (7 us) after its stop bit, inside the 1.5-bit window; a servo 2.5 % fast
    (1016-cycle bit) counts its full 100 us from where it samples the stop bit. The rule before 25 December judged
    from DIR's fall and gave a false VIOLATION; measured from the stop bit's rise the reply passes."""
    bus, dr = reply_exchange(MidServo(bit=1016, rdt=6000), release=420)
    assert stop_rise_to_reply(bus, dr) >= 6000
    now = reply_judged(bus, dr)
    assert now["VIOL"] == 0 and now["PASS"] == 1, now
    assert reply_judged(bus, dr, RULE_BEFORE)["VIOL"] == 1


def test_a_delay_timer_3_percent_fast_is_not_accused():
    """(b) Player 1 % slow (1052-cycle bit) releasing 420 cycles late; servo 3 % fast in both its bit (1011) and
    its delay timer (97 us, 5820 cycles), counting from its stop sample. Measured from the stop bit's rise the
    reply comes about 99.3 us later: under 100 us, so `min: RDT` accuses it; RDT * 97 / 100 does not."""
    bus, dr = reply_exchange(MidServo(bit=1011, rdt=5820), release=420, player_bit=1052)
    assert stop_rise_to_reply(bus, dr) < 6000
    now = reply_judged(bus, dr)
    assert now["VIOL"] == 0 and now["PASS"] == 1, now
    assert reply_judged(bus, dr, RULE_BEFORE)["VIOL"] == 1
    assert reply_judged(bus, dr, RULE_RDT)["VIOL"] == 1


def test_nominal_timing_passes():
    """(c) The Player's own release (at its stop bit's end) and a servo on time."""
    bus, dr = reply_exchange(Servo())
    now = reply_judged(bus, dr)
    assert now["VIOL"] == 0 and now["PASS"] == 1, now


def test_the_known_limit_a_reply_10_us_early_can_pass():
    """(d) The cost of measuring from the stop bit's rise: a servo that waits only 90 us, counted from its stop
    sample, still gets PASS. A PASS says the servo waited at least about 88.5 us (from the middle) or 80 us (from
    the end), not the full 100 us (said in the contract and the docs)."""
    bus, dr = reply_exchange(MidServo(rdt=90 * 60))
    now = reply_judged(bus, dr)
    assert now["VIOL"] == 0 and now["PASS"] == 1, now


def test_a_servo_waiting_two_thirds_of_its_delay_is_accused():
    """(e) 66.7 us (4000 cycles) instead of 100, counted from the stop bit's end (the latest origin)."""
    bus, dr = reply_exchange(Servo(rdt=4000))
    now = reply_judged(bus, dr)
    assert now["VIOL"] == 1 and now["PASS"] == 0, now

def test_a_last_byte_ending_in_a_one_leaves_the_reply_unjudged():
    """The rule's cost: when the last byte's top bit is 1 the last rise is earlier than the stop bit, so even an
    early reply gets no answer (said in the contract and the docs)."""
    ping = packet(1, 0x01)
    assert ping[-1] >> 7 == 0
    alt = None
    for ident in range(1, 253):
        q = packet(ident, 0x01)
        if q[-1] >> 7:
            alt = (ident, q)
            break
    ident, q = alt
    b, e, s = exchange(q, Servo(ident=ident, rdt=40 * 60))
    reply = judged("dynamixel", b.wave("bus"), b.wave("dir"))["reply"]
    assert s.sent and reply["VIOL"] == 0 and reply["PASS"] == 0, reply


@pytest.mark.parametrize("bit", [1012, 1073])  # 1 / 57,600 s at 3 % fast and 3 % slow
def test_the_receiver_reads_a_servo_3_percent_off(bit):
    exchange(PING_1, Servo(bit=bit), outs=[v for x in STATUS_1 for v in (0, x)] + [1])

